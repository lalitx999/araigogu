import tempfile

import bcrypt
from django.contrib.auth import authenticate
from django.core.management import CommandError, call_command
from django.test import TestCase

from accounts import legacy
from accounts.models import LegacyImport, User
from chat.models import ChatSession, Message
from community.models import Comment, Follow, Like, Post

PHP_HASH = bcrypt.hashpw(b"old-secret-1", bcrypt.gensalt(rounds=4)).decode().replace("$2b$", "$2y$", 1)

DUMP = f"""-- phpMyAdmin SQL Dump
SET time_zone = "+00:00";
INSERT INTO `users` (`id`, `email`, `password`, `fullname`, `role`, `created_at`, `bio`, `avatar_archetype`) VALUES
(1, 'Old@Example.com', '{PHP_HASH}', 'Old User', 'user', '2025-12-11 14:05:29', 'it''s me', 'G'),
(2, 'taken@example.com', '{PHP_HASH}', 'Dup', 'admin', '2025-12-12 10:00:00', NULL, 'crab'),
(3, 'nopass@example.com', 'md5thing', '', 'user', '2025-12-13 10:00:00', NULL, NULL);
INSERT INTO `chat_sessions` (`id`, `user_id`, `title`, `language`, `difficulty`, `learning_goal`, `created_at`, `updated_at`) VALUES
(10, 1, 'Hello, world; (test)', 'ja', 'elementary', NULL, '2025-12-13 17:00:00', '2025-12-13 18:00:00'),
(11, 2, 'mine', 'en', 'intermedia', 'goal', '2025-12-14 17:00:00', '2025-12-14 17:00:00'),
(12, 99, 'orphan', 'ja', 'n5', NULL, '2025-12-14 17:00:00', '2025-12-14 17:00:00');
INSERT INTO `messages` (`id`, `session_id`, `user_id`, `sender`, `message`, `ai_response`, `created_at`, `language`, `difficulty`, `topic`) VALUES
(100, 10, 1, 'user', 'line1\\nline2 \\'quoted\\'', NULL, '2025-12-13 17:46:34', 'ja', 'n5', NULL),
(101, 10, 1, 'ai', 'full answer', 'short', '2025-12-13 17:46:40', 'ja', 'n5', 'greeting'),
(102, 10, 1, 'ai', NULL, 'only here', '2025-12-13 17:47:00', 'ja', 'n5', NULL),
(103, 10, 1, 'user', '', NULL, '2025-12-13 17:48:00', 'ja', 'n5', NULL);
INSERT INTO `posts` (`id`, `user_id`, `content`, `original_content`, `ai_moderated`, `created_at`) VALUES
(5, 1, 'first post', NULL, 0, '2025-12-15 08:00:00');
INSERT INTO `post_comments` (`id`, `post_id`, `user_id`, `comment`, `is_ai`, `created_at`) VALUES
(7, 5, 3, 'from P''Ryu', 1, '2025-12-15 09:00:00'),
(8, 5, 2, 'nice', 0, '2025-12-15 09:30:00');
INSERT INTO `post_likes` (`id`, `post_id`, `user_id`, `created_at`) VALUES
(1, 5, 2, '2025-12-15 10:00:00'), (2, 5, 2, '2025-12-15 10:01:00');
INSERT INTO `follow_requests` (`id`, `follower_id`, `following_id`, `status`, `created_at`, `updated_at`) VALUES
(1, 2, 1, 'accepted', '2025-12-16 10:00:00', NULL), (2, 1, 2, 'pending', '2025-12-16 10:00:00', NULL),
(3, 1, 1, 'accepted', '2025-12-16 10:00:00', NULL);
INSERT INTO `consent_logs` (`id`, `user_id`, `policy_version`, `consented_at`, `ip_address`, `platform`) VALUES
(1, 1, '1.0', '2025-12-11 14:05:30', '203.0.113.9', 'web'), (2, 3, '1.0', NULL, 'not-an-ip', NULL);
"""


class LegacyImportTests(TestCase):
    def setUp(self):
        self.existing = User.objects.create_user("taken@example.com", "pw-pw-pw-12", full_name="New Me")
        f = tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8")
        f.write(DUMP)
        f.close()
        self.path = f.name

    def test_parser_handles_escapes_quotes_and_nulls(self):
        rows = legacy.read_dump(self.path)
        self.assertEqual(rows["users"][0]["bio"], "it's me")
        self.assertEqual(rows["chat_sessions"][0]["title"], "Hello, world; (test)")
        self.assertEqual(rows["messages"][0]["message"], "line1\nline2 'quoted'")
        self.assertIsNone(rows["messages"][0]["ai_response"])
        self.assertEqual(len(rows["post_likes"]), 2)

    def test_import(self):
        stats = legacy.run(self.path)
        old = User.objects.get(email="old@example.com")
        self.assertTrue(old.email_verified)
        self.assertEqual((old.full_name, old.archetype, old.bio), ("Old User", "G", "it's me"))
        self.assertEqual(old.date_joined.isoformat(), "2025-12-11T14:05:29+00:00")
        self.assertEqual(User.objects.get(email="nopass@example.com").full_name, "nopass")
        self.assertFalse(User.objects.get(email="nopass@example.com").has_usable_password())

        # the existing account is kept as is and gets its old chat; nobody becomes staff
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.full_name, "New Me")
        self.assertTrue(ChatSession.objects.filter(user=self.existing, title="mine").exists())
        self.assertFalse(User.objects.filter(is_staff=True).exists())

        s = ChatSession.objects.get(title="Hello, world; (test)")
        self.assertEqual((s.difficulty, s.created_at.isoformat()), ("beginner", "2025-12-13T17:00:00+00:00"))
        self.assertEqual(ChatSession.objects.get(title="mine").difficulty, "intermediate")
        msgs = list(s.messages.order_by("created_at").values_list("role", "content", "topic"))
        self.assertEqual(msgs, [("user", "line1\nline2 'quoted'", ""), ("assistant", "full answer", "greeting"),
                                ("assistant", "only here", "")])

        self.assertEqual(Comment.objects.get(is_ai=True).author, None)
        self.assertEqual(Like.objects.count(), 1)
        self.assertEqual(list(Follow.objects.values_list("follower__email", "following__email")),
                         [("taken@example.com", "old@example.com")])
        self.assertEqual(old.consents.get().ip_address, "203.0.113.9")
        self.assertEqual(stats["users_matched_existing"], 1)
        self.assertEqual(stats["chat_sessions_skipped_no_user"], 1)
        self.assertEqual(stats["messages_skipped_empty"], 1)
        self.assertEqual(stats["users_admin_in_old_site_not_made_admin"], 0)  # that one already existed

    def test_old_password_works_and_is_upgraded(self):
        legacy.run(self.path)
        self.assertIsNone(authenticate(email="old@example.com", password="wrong"))
        user = authenticate(email="old@example.com", password="old-secret-1")
        self.assertIsNotNone(user)
        user.refresh_from_db()
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))  # re-hashed on first login
        self.assertIsNotNone(authenticate(email="old@example.com", password="old-secret-1"))

    def test_dry_run_saves_nothing_and_a_second_run_is_refused(self):
        call_command("import_legacy", self.path, "--dry-run", stdout=open("/dev/null", "w"))
        self.assertFalse(Post.objects.exists())
        self.assertFalse(LegacyImport.objects.exists())
        call_command("import_legacy", self.path, stdout=open("/dev/null", "w"))
        self.assertEqual(Message.objects.count(), 3)
        with self.assertRaises(CommandError):
            call_command("import_legacy", self.path, stdout=open("/dev/null", "w"))
        self.assertEqual(Message.objects.count(), 3)
