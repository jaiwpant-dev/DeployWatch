"""One-click GitHub connect via a GitHub App installation.

A user installs the DeployWatch GitHub App on the repositories they
choose; GitHub then delivers push/deployment_status webhooks for
those repositories to the existing signed ``/webhooks/github``
endpoint automatically — no per-repository webhook and no secret
copying for the user. See docs/GITHUB-APP-SETUP.md for the one-time
developer setup (free GitHub App + Render environment variables).
"""
