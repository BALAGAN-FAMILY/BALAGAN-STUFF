# Architecture

This directory is reserved for architecture notes for the future BALAGAN / STUFF platform.

At this stage the repository is organizational only. It does not define a shared runtime, containers, database runtime, VPN runtime, payment runtime, or production deployment path.

Initial architecture work should focus on:

- module boundaries;
- ownership of bot, web, admin, billing, subscriptions, provisioning, and analytics;
- safe migration boundaries between BALAGAN and StuffNET;
- production constraints that must not be changed without a dedicated migration plan.

