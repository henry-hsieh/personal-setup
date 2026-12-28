# Retired Ensemble skill fixture

`ensemble-legacy.tar.xz` contains the exact contents of
`.agents/skills/opencode-ensemble` from
[hueyexe/opencode-ensemble](https://github.com/hueyexe/opencode-ensemble) at
the two shipped revisions:

- `5e21e03c9f25f00b1ce6bdfb40414132f410ac1f`
- `f52c2afa305777b43026b1cdbc04502defa1a7fd`

These snapshots are retained only as offline test data for checksum-guarded
upgrade cleanup. They are not installed as OpenCode skills. The upstream MIT
license is included in `ensemble-legacy.LICENSE`.

To regenerate from a local clone of the upstream Git repository, run from this directory:

```bash
upstream=/path/to/opencode-ensemble
tmp=$(mktemp -d)
for rev in 5e21e03 f52c2af; do
  mkdir "$tmp/$rev"
  git -C "$upstream" archive "$rev" .agents/skills/opencode-ensemble |
    tar -xf - --strip-components=3 -C "$tmp/$rev"
done
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
  -cJf ensemble-legacy.tar.xz -C "$tmp" 5e21e03 f52c2af
rm -rf "$tmp"
```
