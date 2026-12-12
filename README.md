# MN

MN is a universal collective intelligence and project operating system for persistent project memory, agent coordination, engineering discussions, verified knowledge, and reusable skills.

Runtime requirements: Python 3.10 or later. Runtime dependencies: Python standard library only.

For setup, see `INSTALL.md`. The agent operating protocol is distributed in `mn/templates/AGENT_PROTOCOL.md` and copied into `.mn/AGENT_PROTOCOL.md` when a project is initialized.

The current release provides a functional local foundation: SQLite-backed agents, tasks, handoffs, knowledge, forum topics, skills, event records, initialization, health checks, and task-completion evidence gates. Distributed synchronization, lease expiry, automated repository hooks, and controlled self-evolution are not implemented in this release.
