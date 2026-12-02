from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ClientProfile


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_client_profile(sender, instance, created, **kwargs):
    if created:
        ClientProfile.objects.create(
            user=instance,
            name=instance.get_full_name() or instance.get_username(),
        )
