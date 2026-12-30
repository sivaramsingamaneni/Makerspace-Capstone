"""Ordinary Makerspace V2 ASGI entrypoint."""

from app.application import create_app as create_app

app = create_app()
