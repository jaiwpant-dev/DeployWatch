"""Shared core: configuration, database session, security.

Security covers the SSRF guard, webhook HMAC verification, and the MVP
access key. Shared ownership; changes here are reviewed by both developers.
"""
