from django.conf import settings
from django.db import models

TOPICS = [
    "general", "japanese", "food", "travel", "education",
    "pet", "entertainment", "technology", "health", "question",
]


class Post(models.Model):
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="posts")
    content = models.TextField(max_length=1000)
    original_content = models.TextField(blank=True, help_text="ข้อความเดิมก่อน AI แก้ไข")
    ai_moderated = models.BooleanField(default=False)
    needs_review = models.BooleanField(default=False, help_text="AI ตรวจไม่ได้ ให้แอดมินตรวจ")
    topic = models.CharField(max_length=40, default="general")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"#{self.pk} {self.content[:40]}"


class Comment(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                               related_name="comments")
    body = models.CharField(max_length=500)
    is_ai = models.BooleanField(default=False)  # P'Ryu; author is NULL
    needs_review = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.display_name}: {self.body[:40]}"

    @property
    def avatar_url(self):
        from django.templatetags.static import static
        return self.author.avatar_url if self.author else static("img/ryu-128.webp")

    @property
    def display_name(self):
        return "พี่ริว" if self.is_ai or not self.author else self.author.full_name


class _UserPost(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="%(class)ss")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        constraints = [models.UniqueConstraint(fields=["user", "post"], name="uniq_%(class)s_user_post")]

    def __str__(self):
        return f"{type(self).__name__} user={self.user_id} post={self.post_id}"


class Like(_UserPost):
    pass


class Bookmark(_UserPost):
    pass


class Repost(_UserPost):
    pass


class Follow(models.Model):
    follower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="following_set")
    following = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="follower_set")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["follower", "following"], name="uniq_follow"),
            models.CheckConstraint(condition=~models.Q(follower=models.F("following")), name="no_self_follow"),
        ]

    def __str__(self):
        return f"{self.follower_id} -> {self.following_id}"


class Notification(models.Model):
    """Something that happened to the recipient's account or posts. actor NULL = P'Ryu."""

    LIKE, REPOST, COMMENT, RYU, FOLLOW = "like", "repost", "comment", "ryu", "follow"
    PAID, EXPIRING = "paid", "expiring"  # billing; sent as P'Ryu, link to the plans page
    VERBS = [(LIKE, "ถูกใจโพสต์ของคุณ"), (REPOST, "รีโพสต์โพสต์ของคุณ"), (COMMENT, "คอมเมนต์โพสต์ของคุณ"),
             (RYU, "คอมเมนต์โพสต์ของคุณ"), (FOLLOW, "เริ่มติดตามคุณ"),
             (PAID, "แจ้งว่าชำระเงินสำเร็จ แพ็กเกจของคุณพร้อมใช้งานแล้ว"),
             (EXPIRING, "เตือนว่าแพ็กเกจของคุณจะหมดอายุในไม่กี่วัน ต่ออายุได้ที่หน้าแพ็กเกจ")]

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                              related_name="+")
    verb = models.CharField(max_length=10, choices=VERBS)
    post = models.ForeignKey(Post, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    comment = models.ForeignKey(Comment, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "read_at"], name="notif_recipient_unread")]

    def __str__(self):
        return f"{self.recipient_id}: {self.verb} by {self.actor_id}"

    @property
    def actor_name(self):
        return "พี่ริว" if self.actor is None else self.actor.full_name

    @property
    def actor_avatar(self):
        from django.templatetags.static import static
        return static("img/ryu-128.webp") if self.actor is None else self.actor.avatar_url

    @property
    def text(self):
        return dict(self.VERBS)[self.verb]

    @property
    def url(self):
        from django.urls import reverse
        if self.verb in (self.PAID, self.EXPIRING):
            return reverse("billing:pricing")
        if self.post_id:
            return reverse("community:detail", args=[self.post_id])
        return reverse("community:profile", args=[self.actor_id]) if self.actor_id else reverse("community:feed")
