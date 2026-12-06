"""Automated browser-test API only. Never used by normal runtime."""

from evidenceos.answering.provider import DeterministicProvider
from evidenceos.api.app import create_app
from evidenceos.config import Settings

app = create_app(Settings(), generation_provider=DeterministicProvider())
