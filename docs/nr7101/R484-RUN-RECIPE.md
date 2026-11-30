# r484 staged on the NR7101 — run recipe

Built 2026-11-29 from `Amperstrand/lpac` branch `fix/no-cancel-on-error`
(tip `b8f921b`), the branch that actually carries the r484 content. NOTE the
release URL `Amperstrand/lpac-openwrt` does not exist (404) and
`Amperstrand/lpac` has no matching release asset — do not waste time looking for
one; build from source.

## What is in it

| Fix | Verified present |
|---|---|
| default MSS 120 -> 250 (SGP.22 §2.5.5) | `euicc/euicc.c` `es10x_mss = 250` |
| `LPAC_APDU_AT_TIMEOUT_MS` per-APDU deadline override | in `driver_apdu_at.so` |
| `LPAC_DEBUG_ES10B=1` raw card-reply hex dump | yes |
| `-b FILE` offline BPP replay (port of conwrt #890) | yes |
| never cancel the DP order on error paths | yes, prints `no_cancel_on_error_order_preserved` |

## Build (host, 25.12.4 SDK)

```sh
cmake -S <src> -B /tmp/lpac-r484-build -G "Unix Makefiles" \
  -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=mipsel \
  -DCMAKE_C_COMPILER=<sdk>/staging_dir/toolchain-mipsel_24kc_gcc-14.3.0_musl/bin/mipsel-openwrt-linux-musl-gcc \
  -DBUILD_TESTING=OFF \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=TRUE \
  -DLPAC_WITH_APDU_AT=ON -DLPAC_WITH_APDU_PCSC=OFF -DLPAC_WITH_APDU_MBIM=OFF \
  -DLPAC_WITH_APDU_QMI=OFF -DLPAC_WITH_APDU_QMI_QRTR=OFF -DLPAC_WITH_APDU_UQMI=OFF \
  -DLPAC_WITH_HTTP_CURL=OFF
make -j4
```

**`-DBUILD_TESTING=OFF` is required** — otherwise configure dies on
`Could NOT find Criterion` (tests are host-only).

## Deployment shape — this fork is MODULAR, not a single static binary

Unlike our earlier 77 KB AT-only build, this one loads drivers as shared
objects. A flat copy fails with `Error loading shared library
libeuicc-driver-loader.so.2`. Required layout on the router:

```
/tmp/r484/lpac
/tmp/r484/lib/   libeuicc.so.2, liblpac-utils.so, libeuicc-driver-loader.so.2,
                 libeuicc-drivers.so.2  (+ unversioned symlinks)
/tmp/r484/driver/ driver_apdu_at.so, driver_apdu_at_csim.so,
                  driver_apdu_stdio.so, driver_http_stdio.so
```

Soname traps hit while assembling this: the loader needs
`libeuicc-drivers.so.2` (not `libeuicc-drivers.so`) and
`libeuicc-driver-loader.so.2`. Ship the versioned names **and** the symlinks.

## Run

```sh
cd /tmp/r484
export LPAC_DRIVER_HOME=/tmp/r484 LD_LIBRARY_PATH=/tmp/r484/lib
export LPAC_APDU=at LPAC_APDU_AT_DEVICE=/dev/ttyUSB2
export LPAC_APDU_AT_TIMEOUT_MS=30000          # the timeout hypothesis
export LPAC_DEBUG_ES10B=1 LIBEUICC_DEBUG_APDU=1   # run BOTH
```

`LPAC_DRIVER_HOME` is what makes the whole thing live in /tmp — no install, no
overlay change, fully reversible.

## Verified on the unit (2026-11-29)

- `version` -> `2.3.0.r35.b8f921b44c87` (r484 confirmed)
- `profile list` -> `[]`, card healthy through the new build
- `download -b /nonexistent` -> `no_cancel_on_error_order_preserved` + `bpp_file: cannot open`, **no DP contact, no cancel**
- `download -b <malformed b64>` -> **the full load stage RAN** and reported
  `initialise_secure_channel,(no_str_available)` instead of `unknown,unknown`,
  then `no_cancel_on_error_order_preserved`

That last one is the whole point: the load stage is now observable and costs
nothing, and a failed attempt cannot destroy an order.

## Hashes

- bundle tarball `2906a171b9a163edf79127eca127ac2219b1e0cd58998f9b1d10e464af8169d6`
- `/tmp/r484/lpac` `61d3f7950ba4241515ae6b7ef4923618955d7bdb27750f22e5d7dcdfa64f2d65`

## Warning the binary itself prints

```
WARNING: AT driver is for demo purposes only.
WARNING: AT driver strictly complies with "ETSI TS 127 007".
WARNING: Some operations (e.g: download, delete, etc.), may fail due to
         insufficient response time.
```

That third line is the timeout hypothesis speaking, from upstream's own mouth.
