# 0032: Runner steps get a login shell's environment

## Context

A runner step runs in the slot through systemd, not under a login shell, so it lacks the egress routes' variables and
the user profile on PATH, where the agent is.

## Decision

Each step gets the egress routes' variables, taken from the first slot's guest (every slot is declared alike, so one
guest stands for all), and a PATH of the wrappers, the user's per-user profile and the system profile.

## Consequence

A step finds the agent and its routes as a login shell in the slot would; a slot declared differently from the first would not get its own routes.
