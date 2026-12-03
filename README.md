# legacy-compat

Downloads for LuneOS's legacy webOS compatibility: what the image cannot
carry, fetched on the device when its owner opts in at First Use. The files
are assets of dated releases (`YYYYMMDD`) and pinned by SHA-256 and size in
the recipe that fetches them. A file is never replaced under the same name: a
new build goes into a new release.

| file | fetched by | what it is |
|---|---|---|
| `pdk-luneos-armel-<commit>.tar.xz` | `pdk-installer` (`PDK_SHIMS_*`) | pdk-luneos's armel shims and `pdk-run`: `make dist` at that commit |
| `palm-overlay-<n>.tar.xz` | `pdk-installer` (`PDK_PALM_OVERLAY_*`) | HP Palm's libraries and fonts for PDK games: pdk-luneos's `tools/mk-palm-overlay` from the webOS 3.0.5 TouchPad and 2.1.1 Veer images |
| `mojo-framework-<commit>.tar.xz` | `mojo-framework-installer` | HP Palm's Mojo 1 and Mojo 2 frameworks with the LuneOS adaptations: `git archive` of webOS-ports/mojo-framework at that commit |

Each release also carries `SHA256SUMS`.

The Debian armel libraries PDK games also need come from Debian itself,
pinned in pdk-luneos's `tools/debian-armel.lock`.

HP Palm's files are proprietary; their use is subject to HP's terms.

## Rebuilding a file

Every file is reproducible: the same inputs give the same SHA-256.

```sh
# pdk-luneos-armel-<commit>.tar.xz
git -C pdk-luneos checkout <commit>
make -C pdk-luneos SYSROOT=<armel sysroot> dist

# palm-overlay-<n>.tar.xz
pdk-luneos/tools/mk-palm-overlay --touchpad <3.0.5 rootfs> --veer <2.1.1 rootfs> \
    --out palm-overlay-<n>.tar.xz

# mojo-framework-<commit>.tar.xz
git -C mojo-framework archive --format=tar <commit> \
    mojo mojo2 mojocommon mojo.core prototype mojo-core.js \
    | xz -9e -T1 > mojo-framework-<commit>.tar.xz
```
