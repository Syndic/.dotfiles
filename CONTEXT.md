# Dotfiles

Bootstraps a macOS or Debian/Ubuntu machine and keeps its packages, settings and dotfiles in line with this repo.

## Language

**Baseline environment**:
What a freshly set-up supported machine provides before the bootstrap installs anything: macOS with the Xcode Command Line Tools (whose `python3` is 3.9), or Debian/Ubuntu with phase 1's apt prerequisites. Bootstrap and uninstall code that runs before a current Python is installed is limited to what it offers.
_Avoid_: runtime

### Configuration

**Configuration target**:
What an install is run for, chosen by name: it brings in the common scope, one group scope from each group set, and its own host scope.
_Avoid_: host profile

**Configuration scope**:
Something that can have a configuration bundle: common, a group, or a host. Where one value wins, the host scope outranks the group scopes, which outrank common; group scopes are unranked peers, so two of them supplying the same single-winner value is a configuration error.
_Avoid_: segment, layer, source layer

**Configuration bundle**:
Everything one configuration scope defines: its variables, Brewfile, package lists and home source.
_Avoid_: overlay

### Dotfiles

**Home source**:
The part of a configuration bundle that is linked into `$HOME`.
_Avoid_: managed files, managed content, source layer

**Linked directory**:
A directory in `$HOME` that is a single symlink to a directory in one scope's home source, so everything created inside it lands in the checkout.
_Avoid_: whole-directory link, directory symlink

**Managed symlink**:
A symlink in `$HOME` that resolves inside the checkout: either a link to a single file in a home source, or a linked directory.
_Avoid_: managed link, linked file
