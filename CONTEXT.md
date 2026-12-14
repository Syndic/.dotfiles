# Dotfiles

Bootstraps a macOS or Debian/Ubuntu machine and keeps its packages, settings and dotfiles in line with this repo.

## Language

**Baseline environment**:
What a freshly set-up supported machine provides before the bootstrap installs anything: macOS with the Xcode Command Line Tools (whose `python3` is 3.9), or Debian/Ubuntu with phase 1's apt prerequisites. Bootstrap and uninstall code that runs before a current Python is installed is limited to what it offers.
_Avoid_: runtime

**Source layer**:
One of the `home_source/` roots (common, a group, or the host) whose contents are linked into `$HOME`. The host layer outranks the group layers, which outrank common; group layers are unranked peers, so two of them supplying the same path is a configuration error.
_Avoid_: overlay, home_source layer

**Linked directory**:
A directory in `$HOME` that is a single symlink to a directory in one source layer, so everything created inside it lands in the checkout.
_Avoid_: whole-directory link, directory symlink

**Managed symlink**:
A symlink in `$HOME` that resolves inside the checkout: either a link to a single file in a source layer, or a linked directory.
_Avoid_: managed link, linked file
