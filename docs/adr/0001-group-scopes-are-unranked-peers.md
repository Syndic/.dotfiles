# 1. Group scopes are unranked peers

## Status

Accepted.

## Context

A configuration target brings in the common scope, one group scope from each group set, and its own
host scope (see `CONTEXT.md`). Each scope's configuration bundle can supply the same setting, so the
roles need a rule for combining them. Settings fall into two kinds:

- **Settings that union.** Package lists (Brewfiles, apt, flatpak) take every entry from every
  scope. The order of the scopes changes nothing about what ends up installed, so it doesn't matter
  which group comes first.
- **Settings where one value wins.** All but one entry is dropped: a path in `$HOME` can link to one
  home source's file only, and a macOS defaults key or dock item has one value. Something has to
  decide which scope's entry wins.

For the second kind, host over group over common is easy to read from the configuration: the more
specific scope wins. Between two group scopes there is no such order. They come from different group
sets (`purpose` and `os` today), and neither is more specific than the other.

## Decision

Where one value wins, the host scope outranks the group scopes, which outrank common. Group scopes
are unranked peers: if two group scopes supply the same single-winner value, the configuration is
invalid. The run fails before it changes anything and names the value and the scopes that supply
it.

An entry in the host scope at the same value doesn't make it valid. A reader still can't tell which
group was meant, and removing the host entry later would bring the ambiguity back.

Each single-winner setting carries its own check. The dotfiles role's manifest build has one (two
group home sources supplying the same path). macOS defaults and dock items are next (#229).
Settings that union need no check.

## Alternatives considered

**Rank group scopes by `group_sets` order.** The later group set wins. It's deterministic, but the
winner can't be seen in either group's configuration, only in the order of a list elsewhere.
Reordering `group_sets` for an unrelated reason would silently change which files land in `$HOME`.

## Consequences

- A value two groups both supply has to move: to common, to the host scopes that need it, or to one
  of the groups.
- `group_sets` order still decides install order for the Brewfile layer, but it never picks a winner
  between groups.
