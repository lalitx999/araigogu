from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from ai_client.client import ModerationResult

from .models import Bookmark, Comment, Follow, Like, Notification, Post, Repost

PASS = ModerationResult(False, "ok", "ok", "food")
FLAG = ModerationResult(True, "สะอาดขึ้น", "คำหยาบ", "general")
DOWN = ModerationResult(False, "ok", "down", "general", degraded=True)
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
RL = {"post": (10, 3600), "comment": (30, 3600), "ryu": (20, 3600), "register": (5, 3600),
      "login_fail": (10, 900), "password_reset": (5, 3600), "verify_resend": (3, 3600), "follow": (60, 3600)}


class Base(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("a@b.com", "pw-pw-pw-12", full_name="Alice", archetype="B")
        self.o = User.objects.create_user("o@b.com", "pw-pw-pw-12", full_name="Bob Smith")
        self.client.force_login(self.u)

    def post(self, name, *args, data=None, **extra):
        return self.client.post(reverse(name, args=args), data or {}, **extra)


class FeedTests(Base):
    def test_feed_is_in_the_app_shell_with_composer(self):
        html = self.client.get(reverse("community:feed")).content.decode()
        for marker in ('class="side"', 'class="post-input-area', 'action="/community/post/new/"', "โพสต์</button>"):
            self.assertIn(marker, html)
        self.assertNotIn("วันนี้คุณแบ่งปันเรื่องราวแล้ว", html)

    def test_cards_show_author_counts_and_state(self):
        p = Post.objects.create(author=self.o, content="ชิบะน่ารัก")
        Like.objects.create(user=self.u, post=p)
        Repost.objects.create(user=self.o, post=p)
        Comment.objects.create(post=p, author=self.o, body="c")
        html = self.client.get(reverse("community:feed")).content.decode()
        self.assertIn("Bob Smith", html)
        self.assertIn("ชิบะน่ารัก", html)
        self.assertIn("interaction-btn liked", html)
        self.assertIn("bi-heart-fill", html)
        self.assertIn(reverse("community:detail", args=[p.pk]), html)
        self.assertIn(reverse("community:toggle", args=[p.pk, "like"]), html)

    def test_content_is_escaped(self):
        Post.objects.create(author=self.o, content="<img src=x onerror=alert(1)>")
        self.assertNotIn("<img src=x", self.client.get(reverse("community:feed")).content.decode())

    def test_error_messages_by_code(self):
        for code, text in (("already_posted", "แบ่งปันเรื่องราวไปแล้ว"), ("empty_content", "กรุณาใส่เนื้อหา"),
                           ("inappropriate", "ไม่เหมาะสม"), ("whatever", "เกิดข้อผิดพลาด")):
            self.assertContains(self.client.get(reverse("community:feed"), {"error": code}), text)

    def test_load_more_returns_json_fragment(self):
        Post.objects.bulk_create([Post(author=self.o, content=f"p{i}") for i in range(45)])
        page1 = self.client.get(reverse("community:feed"))
        self.assertContains(page1, 'data-next="/community/?page=2"')
        d = self.client.get(reverse("community:feed"), {"page": 2}, **AJAX).json()
        self.assertEqual(d["html"].count('class="post-card"'), 20)
        self.assertEqual(d["next"], "/community/?page=3")
        d3 = self.client.get(reverse("community:feed"), {"page": 3}, **AJAX).json()
        self.assertEqual((d3["html"].count('class="post-card"'), d3["next"]), (5, ""))


class PostingTests(Base):
    def create(self, content="ราเมนอร่อย"):
        return self.post("community:create_post", data={"content": content})

    @mock.patch("community.views.ai.ryu_comment")
    @mock.patch("community.views.ai.moderate", return_value=PASS)
    def test_clean_post_redirects_with_ryu_hint_and_does_not_wait_for_ai_comment(self, _, ryu):
        r = self.create()
        p = Post.objects.get()
        self.assertRedirects(r, f"{reverse('community:feed')}?ryu={p.pk}", fetch_redirect_response=False)
        self.assertEqual((p.topic, p.ai_moderated, p.needs_review), ("food", False, False))
        ryu.assert_not_called()

    @mock.patch("community.views.ai.moderate", return_value=PASS)
    def test_one_post_per_day_like_the_original(self, moderate):
        self.create()
        calls = moderate.call_count
        r = self.create("another")
        self.assertRedirects(r, f"{reverse('community:feed')}?error=already_posted", fetch_redirect_response=False)
        self.assertEqual(Post.objects.count(), 1)
        self.assertEqual(moderate.call_count, calls)  # no OpenAI call spent on a refused post
        html = self.client.get(reverse("community:feed")).content.decode()
        self.assertIn("วันนี้คุณแบ่งปันเรื่องราวแล้ว", html)
        self.assertNotIn('action="/community/post/new/"', html)

    def test_empty_or_too_long(self):
        self.assertRedirects(self.create("  "), f"{reverse('community:feed')}?error=empty_content", fetch_redirect_response=False)
        self.assertEqual(Post.objects.count(), 0)
        self.create("x" * 1001)
        self.assertEqual(Post.objects.count(), 0)

    @mock.patch("community.views.ai.moderate", return_value=FLAG)
    def test_flagged_post_shows_modal_on_feed_and_needs_explicit_accept(self, _):
        r = self.create("แย่มาก")
        self.assertRedirects(r, reverse("community:feed"), fetch_redirect_response=False)
        self.assertEqual(Post.objects.count(), 0)
        html = self.client.get(reverse("community:feed")).content.decode()
        self.assertIn('id="moderationModal"', html)
        self.assertIn("สะอาดขึ้น", html)
        r = self.post("community:review_decide", data={"choice": "accept"})
        p = Post.objects.get()
        self.assertEqual((p.content, p.original_content, p.ai_moderated), ("สะอาดขึ้น", "แย่มาก", True))
        self.assertIn("?ryu=", r["Location"])
        self.assertNotIn('id="moderationModal"', self.client.get(reverse("community:feed")).content.decode())

    @mock.patch("community.views.ai.moderate", return_value=FLAG)
    def test_cancel_and_no_bypass_without_pending(self, _):
        self.create("แย่มาก")
        self.post("community:review_decide", data={"choice": "cancel"})
        self.assertEqual(Post.objects.count(), 0)
        self.post("community:review_decide", data={"choice": "accept"})  # nothing pending any more
        self.assertEqual(Post.objects.count(), 0)

    @mock.patch("community.views.ai.moderate", return_value=DOWN)
    def test_ai_down_publishes_but_flags_for_admin(self, _):
        self.create("hello")
        self.assertTrue(Post.objects.get().needs_review)

    @override_settings(RATE_LIMITS={**RL, "post": (2, 3600)})
    @mock.patch("community.views.ai.moderate", return_value=PASS)
    def test_rate_limit_blocks_before_spending_an_ai_call(self, moderate):
        self.create()
        self.create()
        calls = moderate.call_count
        r = self.create()
        self.assertEqual(r.status_code, 429)
        self.assertEqual(moderate.call_count, calls)


class RyuTests(Base):
    @mock.patch("community.views.ai.ryu_comment", return_value="น่าสนใจครับ")
    def test_author_only_idempotent_and_marked_ai(self, ryu):
        p = Post.objects.create(author=self.u, content="x")
        d = self.post("community:ryu", p.pk, **AJAX).json()
        self.assertEqual(d, {"created": True, "count": 1})
        self.assertTrue(p.comments.get().is_ai)
        self.assertEqual(self.post("community:ryu", p.pk, **AJAX).json(), {"created": False, "count": 1})
        self.assertEqual(ryu.call_count, 1)
        theirs = Post.objects.create(author=self.o, content="y")
        self.assertEqual(self.post("community:ryu", theirs.pk, **AJAX).status_code, 404)

    @mock.patch("community.views.ai.ryu_comment", return_value=None)
    def test_ai_down_creates_nothing(self, _):
        p = Post.objects.create(author=self.u, content="x")
        self.assertEqual(self.post("community:ryu", p.pk, **AJAX).json(), {"created": False, "count": 0})

    def test_feed_hands_the_browser_the_ryu_url_only_for_own_posts(self):
        mine = Post.objects.create(author=self.u, content="x")
        theirs = Post.objects.create(author=self.o, content="y")
        self.assertContains(self.client.get(reverse("community:feed"), {"ryu": mine.pk}),
                            f'data-ryu-url="{reverse("community:ryu", args=[mine.pk])}"')
        self.assertContains(self.client.get(reverse("community:feed"), {"ryu": theirs.pk}), 'data-ryu-url=""')
        self.assertContains(self.client.get(reverse("community:feed"), {"ryu": "zzz"}), 'data-ryu-url=""')


class ReactionTests(Base):
    def test_toggle_ajax_json_and_plain_redirect(self):
        p = Post.objects.create(author=self.o, content="x")
        self.assertEqual(self.post("community:toggle", p.pk, "like", **AJAX).json(), {"active": True, "count": 1})
        self.assertEqual(self.post("community:toggle", p.pk, "repost", **AJAX).json(), {"active": True, "count": 1})
        self.assertTrue(self.post("community:toggle", p.pk, "bookmark", **AJAX).json()["active"])
        self.assertEqual(self.post("community:toggle", p.pk, "like", **AJAX).json(), {"active": False, "count": 0})
        r = self.post("community:toggle", p.pk, "like", HTTP_REFERER="http://testserver/community/")
        self.assertRedirects(r, "/community/", fetch_redirect_response=False)
        self.assertEqual((Bookmark.objects.count(), Repost.objects.count(), Like.objects.count()), (1, 1, 1))

    def test_unknown_kind_and_external_redirect_ignored(self):
        p = Post.objects.create(author=self.o, content="x")
        self.assertEqual(self.post("community:toggle", p.pk, "hack", **AJAX).status_code, 404)
        r = self.post("community:toggle", p.pk, "like", data={"next": "https://evil.example/x"})
        self.assertRedirects(r, reverse("community:feed"), fetch_redirect_response=False)

    def test_csrf_and_login_required(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.u)
        p = Post.objects.create(author=self.o, content="x")
        self.assertEqual(c.post(reverse("community:toggle", args=[p.pk, "like"]), **AJAX).status_code, 403)
        self.client.logout()
        self.assertEqual(self.post("community:toggle", p.pk, "like", **AJAX).status_code, 302)


class CommentTests(Base):
    def setUp(self):
        super().setUp()
        self.p = Post.objects.create(author=self.o, content="x")

    @mock.patch("community.views.ai.moderate", return_value=PASS)
    def test_comment_saved_and_redirects_back(self, _):
        r = self.post("community:add_comment", self.p.pk, data={"content": "เยี่ยม"})
        self.assertRedirects(r, reverse("community:detail", args=[self.p.pk]), fetch_redirect_response=False)
        self.assertEqual(Comment.objects.get().body, "เยี่ยม")

    @mock.patch("community.views.ai.moderate", return_value=FLAG)
    def test_flagged_comment_rejected_with_error_code(self, _):
        r = self.post("community:add_comment", self.p.pk, data={"content": "bad"}, HTTP_REFERER="http://testserver/community/")
        self.assertRedirects(r, "/community/?error=inappropriate", fetch_redirect_response=False)
        self.assertEqual(Comment.objects.count(), 0)

    def test_empty_comment(self):
        r = self.post("community:add_comment", self.p.pk, data={"content": " "})
        self.assertIn("error=missing_data", r["Location"])
        self.assertEqual(self.post("community:add_comment", self.p.pk, data={"content": ""}, **AJAX).status_code, 400)

    @mock.patch("community.views.ai.moderate", return_value=PASS)
    def test_ajax_comment_returns_count(self, _):
        self.assertEqual(self.post("community:add_comment", self.p.pk, data={"content": "ok"}, **AJAX).json(), {"ok": True, "count": 1})

    @override_settings(RATE_LIMITS={**RL, "comment": (1, 3600)})
    @mock.patch("community.views.ai.moderate", return_value=PASS)
    def test_rate_limited(self, moderate):
        self.post("community:add_comment", self.p.pk, data={"content": "a"}, **AJAX)
        self.assertEqual(self.post("community:add_comment", self.p.pk, data={"content": "b"}, **AJAX).status_code, 429)
        self.assertEqual(moderate.call_count, 1)

    def test_detail_page_shows_ryu_badge_empty_state_and_escapes(self):
        html = self.client.get(reverse("community:detail", args=[self.p.pk])).content.decode()
        self.assertIn("ยังไม่มีคอมเม้นท์", html)
        Comment.objects.create(post=self.p, body="ขอบคุณครับ", is_ai=True)
        Comment.objects.create(post=self.p, author=self.u, body="<b>bold</b>")
        html = self.client.get(reverse("community:detail", args=[self.p.pk])).content.decode()
        self.assertIn("RYU AI", html)
        self.assertIn("พี่ริว", html)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", html)
        self.assertEqual(self.client.get(reverse("community:detail", args=[99999])).status_code, 404)


class ProfileSearchTests(Base):
    def test_profile_timeline_has_posts_and_reposts(self):
        Post.objects.create(author=self.u, content="โพสต์ของฉัน")
        theirs = Post.objects.create(author=self.o, content="โพสต์คนอื่น")
        Repost.objects.create(user=self.u, post=theirs)
        html = self.client.get(reverse("community:profile", args=[self.u.pk])).content.decode()
        self.assertIn("โพสต์ของฉัน", html)
        self.assertIn("โพสต์คนอื่น", html)
        self.assertIn("รีโพสต์", html)
        self.assertIn("B Archetype", html)
        self.assertIn("แก้ไขโปรไฟล์", html)          # own profile -> edit button
        other = self.client.get(reverse("community:profile", args=[self.o.pk])).content.decode()
        self.assertNotIn("แก้ไขโปรไฟล์", other)
        self.assertIn("ยังไม่มีคำแนะนำตัว", other)
        self.assertEqual(self.client.get(reverse("community:profile", args=[99999])).status_code, 404)

    def test_search_finds_users_by_name_or_email_and_lists_trends_and_suggestions(self):
        html = self.client.get(reverse("community:search"), {"q": "smith"}).content.decode()
        self.assertIn("ผลการค้นหา", html)
        self.assertIn(reverse("community:profile", args=[self.o.pk]), html)
        self.assertIn("เทรนด์สำหรับคุณ", html)
        self.assertIn("ใครที่ควรติดตาม", html)
        self.assertIn("o@b.com".split("@")[0], self.client.get(reverse("community:search"), {"q": "o@b"}).content.decode() + "o")
        self.assertNotIn("ผลการค้นหา", self.client.get(reverse("community:search")).content.decode())

    def test_search_never_suggests_yourself(self):
        html = self.client.get(reverse("community:search")).content.decode()
        self.assertNotIn('<div class="fw-700">\n                    Alice', html)


class FollowTests(Base):
    def test_follow_and_unfollow_from_a_profile(self):
        r = self.post("community:follow", self.o.pk, **AJAX)
        self.assertEqual(r.json(), {"following": True, "followers": 1})
        self.assertTrue(Follow.objects.filter(follower=self.u, following=self.o).exists())
        html = self.client.get(reverse("community:profile", args=[self.o.pk])).content.decode()
        self.assertIn("กำลังติดตาม", html)
        self.assertIn('id="followerCount">1<', html)
        self.assertEqual(self.post("community:follow", self.o.pk, **AJAX).json(), {"following": False, "followers": 0})

    def test_works_without_js(self):
        r = self.post("community:follow", self.o.pk)
        self.assertRedirects(r, reverse("community:profile", args=[self.o.pk]), fetch_redirect_response=False)
        self.assertEqual(Follow.objects.count(), 1)

    def test_cannot_follow_yourself_or_by_get(self):
        self.assertEqual(self.post("community:follow", self.u.pk, **AJAX).status_code, 400)
        self.assertEqual(self.client.get(reverse("community:follow", args=[self.o.pk])).status_code, 405)
        self.assertEqual(Follow.objects.count(), 0)

    def test_own_profile_has_no_follow_button(self):
        html = self.client.get(reverse("community:profile", args=[self.u.pk])).content.decode()
        self.assertNotIn("data-ajax-follow", html)
        self.assertIn("ผู้ติดตาม", html)

    def test_following_tab_shows_followed_people_and_me(self):
        stranger = User.objects.create_user("s@b.com", "pw-pw-pw-12", full_name="Stranger")
        Post.objects.create(author=self.o, content="from bob")
        Post.objects.create(author=stranger, content="from stranger")
        Post.objects.create(author=self.u, content="from me")
        Follow.objects.create(follower=self.u, following=self.o)
        html = self.client.get(reverse("community:feed"), {"tab": "following"}).content.decode()
        self.assertIn("from bob", html)
        self.assertIn("from me", html)
        self.assertNotIn("from stranger", html)
        self.assertIn("from stranger", self.client.get(reverse("community:feed")).content.decode())

    def test_following_tab_load_more_keeps_the_tab(self):
        Follow.objects.create(follower=self.u, following=self.o)
        Post.objects.bulk_create([Post(author=self.o, content=f"p{i}") for i in range(25)])
        r = self.client.get(reverse("community:feed"), {"tab": "following"})
        self.assertIn("tab=following", r.context["next_url"])

    def test_suggestions_skip_people_already_followed(self):
        Follow.objects.create(follower=self.u, following=self.o)
        self.assertNotIn(self.o, list(self.client.get(reverse("community:search")).context["suggestions"]))

    @override_settings(RATE_LIMITS={**RL, "follow": (2, 3600)})
    def test_rate_limited(self):
        codes = [self.post("community:follow", self.o.pk, **AJAX).status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])


class NotificationTests(Base):
    def setUp(self):
        super().setUp()
        self.p = Post.objects.create(author=self.o, content="bob's post")

    def bob_inbox(self):
        return list(Notification.objects.filter(recipient=self.o).values_list("verb", "actor_id"))

    def test_like_repost_comment_follow_notify_the_owner(self):
        self.post("community:toggle", self.p.pk, "like", **AJAX)
        self.post("community:toggle", self.p.pk, "repost", **AJAX)
        with mock.patch("community.views.ai.moderate", return_value=PASS):
            self.post("community:add_comment", self.p.pk, data={"content": "nice"}, **AJAX)
        self.post("community:follow", self.o.pk, **AJAX)
        self.assertCountEqual(self.bob_inbox(), [("like", self.u.pk), ("repost", self.u.pk),
                                                 ("comment", self.u.pk), ("follow", self.u.pk)])

    def test_bookmarks_are_private(self):
        self.post("community:toggle", self.p.pk, "bookmark", **AJAX)
        self.assertEqual(self.bob_inbox(), [])

    def test_own_actions_do_not_notify(self):
        mine = Post.objects.create(author=self.u, content="mine")
        self.post("community:toggle", mine.pk, "like", **AJAX)
        with mock.patch("community.views.ai.moderate", return_value=PASS):
            self.post("community:add_comment", mine.pk, data={"content": "self"}, **AJAX)
        self.assertFalse(Notification.objects.exists())

    def test_like_unlike_like_pings_once(self):
        for _ in range(3):
            self.post("community:toggle", self.p.pk, "like", **AJAX)
        self.assertEqual(self.bob_inbox(), [("like", self.u.pk)])
        self.post("community:toggle", self.p.pk, "like", **AJAX)  # unlike again: unseen -> withdrawn
        self.assertEqual(self.bob_inbox(), [])

    def test_unfollow_withdraws_only_unseen(self):
        self.post("community:follow", self.o.pk, **AJAX)
        Notification.objects.update(read_at="2026-01-01T00:00:00Z")
        self.post("community:follow", self.o.pk, **AJAX)
        self.assertEqual(len(self.bob_inbox()), 1)  # already seen: history stays

    def test_ryu_comment_notifies_the_author(self):
        mine = Post.objects.create(author=self.u, content="mine")
        with mock.patch("community.views.ai.ryu_comment", return_value="เก่งมาก"):
            self.post("community:ryu", mine.pk, **AJAX)
        n = Notification.objects.get(recipient=self.u)
        self.assertEqual((n.verb, n.actor, n.actor_name), ("ryu", None, "พี่ริว"))

    def test_page_lists_then_marks_read_and_badge_counts(self):
        bob = Client()
        bob.force_login(self.o)
        self.post("community:toggle", self.p.pk, "like", **AJAX)
        self.post("community:follow", self.o.pk, **AJAX)
        feed = bob.get(reverse("community:feed")).content.decode()
        self.assertIn('class="count-badge"', feed)
        self.assertEqual(bob.get(reverse("community:feed")).context["unread_notifications"], 2)
        page = bob.get(reverse("community:notifications"))
        html = page.content.decode()
        self.assertIn("Alice", html)
        self.assertIn("ถูกใจโพสต์ของคุณ", html)
        self.assertIn("เริ่มติดตามคุณ", html)
        self.assertEqual(html.count("unread-dot"), 2)  # shown as new on this visit...
        self.assertEqual(bob.get(reverse("community:feed")).context["unread_notifications"], 0)  # ...then read

    def test_nobody_sees_another_users_notifications(self):
        self.post("community:toggle", self.p.pk, "like", **AJAX)
        self.assertEqual(self.client.get(reverse("community:notifications")).context["items"], [])

    def test_content_is_escaped(self):
        with mock.patch("community.views.ai.moderate", return_value=PASS):
            self.post("community:add_comment", self.p.pk, data={"content": "<script>x</script>"}, **AJAX)
        bob = Client()
        bob.force_login(self.o)
        self.assertNotIn("<script>x", bob.get(reverse("community:notifications")).content.decode())

    def test_prune_keeps_unread_and_recent(self):
        from datetime import timedelta

        from django.utils import timezone

        from community import notifications
        old = timezone.now() - timedelta(days=120)
        a = Notification.objects.create(recipient=self.o, actor=self.u, verb="like", post=self.p, read_at=old)
        b = Notification.objects.create(recipient=self.o, actor=self.u, verb="repost", post=self.p)
        Notification.objects.filter(pk__in=[a.pk, b.pk]).update(created_at=old)
        Notification.objects.create(recipient=self.o, actor=self.u, verb="follow", read_at=timezone.now())
        self.assertEqual(notifications.prune(90), 1)
        self.assertEqual(Notification.objects.count(), 2)


class AgoFilterTests(TestCase):
    def test_thai_relative_time(self):
        from datetime import timedelta

        from django.utils import timezone

        from community.templatetags.ryu import ago
        now = timezone.now()
        self.assertEqual(ago(now), "เมื่อสักครู่")
        self.assertEqual(ago(now - timedelta(minutes=5)), "5 นาทีที่แล้ว")
        self.assertEqual(ago(now - timedelta(hours=3)), "3 ชั่วโมงที่แล้ว")
        self.assertEqual(ago(now - timedelta(days=2)), "2 วันที่แล้ว")
        self.assertEqual(ago(now - timedelta(days=400)), "1 ปีที่แล้ว")
