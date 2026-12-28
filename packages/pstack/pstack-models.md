# pstack model configuration

These roles inherit the parent session's model unless explicitly configured.
Use pstack-setup-pstack to select installed OpenCode model IDs or variants.
The routing hook is enabled; set `session hook: off` to disable it.

feature, refactoring: inherit-parent
bug-fix: inherit-parent
perf-issue: inherit-parent
hillclimb: inherit-parent
judgment and prose: inherit-parent
strongest judgment: inherit-parent
arena runners: inherit-parent, inherit-parent, inherit-parent, inherit-parent
arena cross-judge pool: inherit-parent
swarm workers: inherit-parent
interrogate reviewers: inherit-parent, inherit-parent, inherit-parent, inherit-parent
thermos reviewers: inherit-parent
no-comments reviewer: inherit-parent

default effort: session
session hook: on
