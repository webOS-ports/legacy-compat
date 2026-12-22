#!/usr/bin/env python3
"""Host tests for mojo/legacy-fetch and mojo/mojo-framework-install.

luna-send is replaced by a script on PATH that keeps the system preferences in
a JSON file and records every call; downloads are file:// URLs of tarballs
built here. No network, no device.

    python3 -I tests/test_mojo_install.py
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

TOP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
FETCH = os.path.join(TOP, "mojo", "legacy-fetch")
INSTALLER = os.path.join(TOP, "mojo", "mojo-framework-install")

FAKE_LUNA = r'''#!/usr/bin/env python3
import json, os, sys
prefs_file, calls_file = os.environ["FAKE_PREFS"], os.environ["FAKE_CALLS"]
args = [a for a in sys.argv[1:] if a not in ("-n", "1", "-f")]
uri, payload = args[0], json.loads(args[1]) if len(args) > 1 else {}
with open(calls_file, "a") as f:
    f.write(json.dumps({"uri": uri, "payload": payload}) + "\n")
prefs = json.load(open(prefs_file)) if os.path.exists(prefs_file) else {}
if uri.endswith("/getPreferences"):
    print(json.dumps({k: prefs[k] for k in payload.get("keys", []) if k in prefs} | {"returnValue": True}))
elif uri.endswith("/setPreferences"):
    prefs.update(payload)
    json.dump(prefs, open(prefs_file, "w"))
    print('{"returnValue": true}')
elif uri.endswith("/createAlert"):
    print('{"returnValue": true, "alertId": "a1"}')
elif uri.endswith("/getStatus"):
    print(os.environ.get("FAKE_NET") or '{"returnValue": true, "wan": {"connected": true}, "wifi": {"state": "disconnected"}}')
else:
    print('{"returnValue": true}')
'''


def sha(b):
    return hashlib.sha256(b).hexdigest()


def tarball(entries):
    """entries: (name, bytes) for a file, (name, None, target) for a symlink,
    (name, None, None, type) for anything else."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tf:
        for e in entries:
            ti = tarfile.TarInfo(e[0])
            if e[1] is not None:
                ti.size = len(e[1])
                tf.addfile(ti, io.BytesIO(e[1]))
            elif len(e) > 3:
                ti.type = e[3]
                tf.addfile(ti)
            else:
                ti.type, ti.linkname = tarfile.SYMTYPE, e[2]
                tf.addfile(ti)
    return buf.getvalue()


MOJO = [("mojo/mojo.js", b"mojo 1"), ("mojocommon/images/x.png", b"png"),
        ("mojo/submissions/506/images", None, "../../../mojocommon/images"), ("mojo-core.js", b"core")]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mojo-install-test.")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dest = self.p("var/lib/mojo-framework")

    def p(self, *a):
        return os.path.join(self.tmp, *a)

    def put(self, name, data):
        with open(self.p(name), "wb") as f:
            f.write(data)
        return "file://" + self.p(name)

    def fetch(self, url, data, *extra):
        r = subprocess.run([sys.executable, "-I", FETCH, "--url", url, "--sha256", sha(data),
                            "--size", str(len(data)), "--dest", self.dest, *extra],
                           capture_output=True, text=True, timeout=60, check=False)
        return r

    def read(self, rel):
        with open(os.path.join(self.dest, rel), "rb") as f:
            return f.read()


class FetchTest(Case):
    def test_installs_with_links(self):
        t = tarball(MOJO)
        r = self.fetch(self.put("m.tar.xz", t), t)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read("mojo/mojo.js"), b"mojo 1")
        self.assertEqual(self.read("mojo/submissions/506/images/x.png"), b"png")
        with open(os.path.join(self.dest, "installed.json")) as f:
            self.assertEqual(json.load(f)["sha256"], sha(t))
        self.assertTrue(r.stdout.rstrip().endswith("progress 100 %d %d done" % (len(t), len(t))))
        for left in (".new", ".old", ".download"):
            self.assertFalse(os.path.exists(self.dest + left), left)

    def test_progress_stays_in_bounds(self):
        t = tarball(MOJO)
        r = self.fetch(self.put("m.tar.xz", t), t)
        pcts = [int(l.split()[1]) for l in r.stdout.splitlines() if l.startswith("progress ")]
        self.assertEqual(pcts, sorted(pcts))
        self.assertTrue(all(0 <= p <= 100 for p in pcts))

    def test_replaces_and_keeps_nothing_old(self):
        t1 = tarball(MOJO + [("mojo/old-only.js", b"x")])
        self.assertEqual(self.fetch(self.put("a.tar.xz", t1), t1).returncode, 0)
        t2 = tarball([("mojo/mojo.js", b"mojo 2")])
        self.assertEqual(self.fetch(self.put("b.tar.xz", t2), t2).returncode, 0)
        self.assertEqual(self.read("mojo/mojo.js"), b"mojo 2")
        self.assertFalse(os.path.exists(os.path.join(self.dest, "mojo/old-only.js")))
        self.assertFalse(os.path.exists(self.dest + ".old"))

    def test_a_stale_new_tree_is_not_reused(self):
        os.makedirs(self.dest + ".new/mojo")
        with open(self.dest + ".new/mojo/stale.js", "w") as f:
            f.write("left by an interrupted run")
        t = tarball(MOJO)
        self.assertEqual(self.fetch(self.put("m.tar.xz", t), t).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.dest, "mojo/stale.js")))

    def test_stops_reading_past_the_pinned_size(self):
        t = tarball(MOJO)
        r = subprocess.run([sys.executable, "-I", FETCH, "--url", self.put("m.tar.xz", t), "--sha256", sha(t),
                            "--size", str(len(t) - 1), "--dest", self.dest],
                           capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("larger than", r.stdout)

    def test_wrong_checksum_keeps_old(self):
        t1 = tarball(MOJO)
        self.assertEqual(self.fetch(self.put("a.tar.xz", t1), t1).returncode, 0)
        t2 = tarball([("mojo/mojo.js", b"evil")])
        url = self.put("b.tar.xz", t2)
        r = subprocess.run([sys.executable, "-I", FETCH, "--url", url, "--sha256", "a" * 64,
                            "--size", str(len(t2)), "--dest", self.dest],
                           capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("error", r.stdout)
        self.assertIn("SHA-256", r.stdout)
        self.assertEqual(self.read("mojo/mojo.js"), b"mojo 1")

    def test_wrong_size(self):
        t = tarball(MOJO)
        url = self.put("a.tar.xz", t)
        for size in (len(t) - 1, len(t) + 1):
            r = subprocess.run([sys.executable, "-I", FETCH, "--url", url, "--sha256", sha(t),
                                "--size", str(size), "--dest", self.dest],
                               capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(r.returncode, 1, size)
            self.assertIn("could not fetch", r.stdout)
            self.assertFalse(os.path.exists(self.dest))

    def test_unreachable(self):
        r = self.fetch("file://" + self.p("missing.tar.xz"), b"x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error could not fetch", r.stdout)

    def test_refuses_escapes(self):
        for bad in ([("../evil", b"x")], [("mojo/l", None, "/etc/passwd")],
                    [("mojo/l", None, "../../../../etc")], [("dev", None, None, tarfile.CHRTYPE)]):
            t = tarball(bad)
            r = self.fetch(self.put("bad.tar.xz", t), t)
            self.assertEqual(r.returncode, 1, (bad, r.stdout))
            self.assertIn("could not unpack", r.stdout)
            self.assertFalse(os.path.exists(self.dest), bad)
        self.assertFalse(os.path.exists(self.p("evil")))

    def test_absolute_names_stay_inside(self):
        # The "data" filter drops the leading slash rather than refusing.
        t = tarball([("/abs", b"x")])
        self.assertEqual(self.fetch(self.put("abs.tar.xz", t), t).returncode, 0)
        self.assertEqual(self.read("abs"), b"x")

    def test_not_a_tarball(self):
        data = b"not a tarball"
        r = self.fetch(self.put("x.tar.xz", data), data)
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not unpack", r.stdout)

    def test_bad_arguments(self):
        r = subprocess.run([sys.executable, "-I", FETCH, "--url", "file:///x", "--sha256", "XYZ",
                            "--size", "1", "--dest", self.dest], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("error "))


class InstallerTest(Case):
    def setUp(self):
        super().setUp()
        self.bin = self.p("bin")
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, "luna-send"), "w") as f:
            f.write(FAKE_LUNA)
        os.chmod(os.path.join(self.bin, "luna-send"), 0o755)
        self.tarball = tarball(MOJO)
        self.conf(self.tarball)

    def conf(self, data, **kw):
        url = self.put("mojo.tar.xz", data)
        c = {"MOJO_DEST": self.dest, "MOJO_FETCH": FETCH, "MOJO_URL": url,
             "MOJO_SHA256": sha(data), "MOJO_SIZE": str(len(data))}
        c.update(kw)
        with open(self.p("sources.conf"), "w") as f:
            f.write("".join(f"{k}='{v}'\n" for k, v in c.items()))

    def prefs(self, **kw):
        with open(self.p("prefs.json"), "w") as f:
            json.dump(kw, f)

    def run_installer(self):
        if os.path.exists(self.p("calls")):
            os.unlink(self.p("calls"))
        env = dict(os.environ, PATH=self.bin + ":" + os.environ["PATH"], MOJO_SOURCES=self.p("sources.conf"),
                   MOJO_RUN=self.p("run"), FAKE_PREFS=self.p("prefs.json"), FAKE_CALLS=self.p("calls"))
        r = subprocess.run(["sh", INSTALLER], env=env, capture_output=True, text=True, timeout=120, check=False)
        calls = []
        if os.path.exists(self.p("calls")):
            with open(self.p("calls")) as f:
                calls = [json.loads(l) for l in f]
        return r, calls

    @staticmethod
    def methods(calls):
        return [c["uri"].rsplit("/", 1)[-1] for c in calls]

    @staticmethod
    def toasts(calls):
        return [c["payload"]["message"] for c in calls if c["uri"].endswith("/createToast")]

    def test_not_opted_in(self):
        self.prefs()
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("createAlert", self.methods(calls))
        self.assertFalse(os.path.exists(self.dest))

    def test_waits_for_the_shared_confirmation(self):
        # The one prompt for all the proprietary extras is extras-confirm's job,
        # not this installer's. Opted in but not yet confirmed, it neither
        # prompts nor downloads: it waits for mojoDownloadConfirmed.
        self.prefs(enableLegacyMojo=True)
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("createAlert", self.methods(calls))
        self.assertIn("waiting", r.stdout)
        self.assertFalse(os.path.exists(self.dest))

    def test_installs_then_nothing_to_do(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read("mojo/mojo.js"), b"mojo 1")
        self.assertIn("launch", self.methods(calls))
        self.assertEqual(self.toasts(calls), ["Classic webOS apps can now be installed and run."])
        with open(self.p("run/progress.json")) as f:
            self.assertEqual(json.load(f)["state"], "done")
        self.assertFalse(os.path.exists(self.p("run/lock")))
        r, calls = self.run_installer()
        self.assertIn("already installed", r.stdout)
        self.assertNotIn("launch", self.methods(calls))

    def test_an_update_installs_without_asking(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.assertEqual(self.run_installer()[0].returncode, 0)
        self.prefs(enableLegacyMojo=True)
        self.conf(tarball([("mojo/mojo.js", b"mojo 1b")]))
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("createAlert", self.methods(calls))
        self.assertEqual(self.read("mojo/mojo.js"), b"mojo 1b")
        self.assertEqual(self.toasts(calls), ["Support for classic webOS apps was updated."])

    def test_a_failed_download_keeps_the_install(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.assertEqual(self.run_installer()[0].returncode, 0)
        self.conf(self.tarball, MOJO_SHA256="c" * 64)
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.toasts(calls), ["Support for classic webOS apps could not be installed."])
        self.assertEqual(self.read("mojo/mojo.js"), b"mojo 1")
        with open(self.p("run/progress.json")) as f:
            self.assertEqual(json.load(f)["state"], "failed")
        self.assertFalse(os.path.exists(self.p("run/lock")))

    def test_no_connection(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.conf(self.tarball, MOJO_URL="file://" + self.p("gone.tar.xz"))
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 75)
        self.assertIn("Check your connection", self.toasts(calls)[0])

    def test_one_at_a_time(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        os.makedirs(self.p("run/lock"))
        r, _ = self.run_installer()
        self.assertEqual(r.returncode, 0)
        self.assertIn("already running", r.stdout)
        self.assertFalse(os.path.exists(self.dest))

    def test_image_without_sources(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.conf(self.tarball, MOJO_URL="")
        r, _ = self.run_installer()
        self.assertEqual(r.returncode, 0)
        self.assertIn("does not say where", r.stdout)
        self.assertFalse(os.path.exists(self.dest))

    # --- retries: exit status 75 has the unit run it again later
    def retry_file(self):
        with open(self.p("run/retry")) as f:
            return f.read().split()

    def with_net(self, net):
        os.environ["FAKE_NET"] = json.dumps(net)
        self.addCleanup(os.environ.pop, "FAKE_NET", None)

    WIFI = {"isInternetConnectionAvailable": True, "wifi": {"state": "connected"}, "wan": {"connected": True}}
    MOBILE = {"isInternetConnectionAvailable": True, "wifi": {"state": "disconnected"}, "wan": {"connected": True}}
    OFFLINE = {"isInternetConnectionAvailable": False, "wifi": {"state": "disconnected"}, "wan": {"connected": False}}

    def test_a_dropped_download_is_tried_again(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.with_net(self.WIFI)
        self.conf(self.tarball, MOJO_URL="file://" + self.p("gone.tar.xz"))
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        self.assertEqual(len(self.toasts(calls)), 1)
        self.assertEqual(self.retry_file(), ["1", "wifi"])
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 75)
        self.assertEqual(self.toasts(calls), [], "one toast, not one per try")
        self.conf(self.tarball)
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.toasts(calls)), 1)
        self.assertFalse(os.path.exists(self.p("run/retry")))

    def test_a_retry_does_not_move_to_mobile_data(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.with_net(self.WIFI)
        self.conf(self.tarball, MOJO_URL="file://" + self.p("gone.tar.xz"))
        self.assertEqual(self.run_installer()[0].returncode, 75)
        self.conf(self.tarball)
        self.with_net(self.MOBILE)
        r, calls = self.run_installer()
        self.assertEqual(r.returncode, 75)
        self.assertNotIn("launch", self.methods(calls))
        self.assertIn("waiting for Wi-Fi", r.stdout)
        self.with_net(self.WIFI)
        self.assertEqual(self.run_installer()[0].returncode, 0)

    def test_a_retry_on_mobile_data_that_was_agreed_to(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.with_net(self.MOBILE)
        self.conf(self.tarball, MOJO_URL="file://" + self.p("gone.tar.xz"))
        self.assertEqual(self.run_installer()[0].returncode, 75)
        self.conf(self.tarball)
        self.assertEqual(self.run_installer()[0].returncode, 0)

    def test_offline_waits_in_silence(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.with_net(self.OFFLINE)
        for _ in range(3):
            r, calls = self.run_installer()
            self.assertEqual(r.returncode, 75)
            self.assertEqual(self.toasts(calls), [])
            self.assertNotIn("launch", self.methods(calls))
        self.assertEqual(self.retry_file()[0], "0", "being offline is not a failed try")
        self.with_net(self.WIFI)
        self.assertEqual(self.run_installer()[0].returncode, 0)

    def test_gives_up_in_the_end(self):
        self.prefs(enableLegacyMojo=True, mojoDownloadConfirmed=True)
        self.with_net(self.WIFI)
        self.conf(self.tarball, MOJO_URL="file://" + self.p("gone.tar.xz"))
        os.makedirs(self.p("run"))
        with open(self.p("run/retry"), "w") as f:
            f.write("9 wifi\n")
        self.assertEqual(self.run_installer()[0].returncode, 1)
        self.assertFalse(os.path.exists(self.p("run/retry")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
