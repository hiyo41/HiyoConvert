"""End-to-end check against a real ffmpeg. Skips if ffmpeg is absent.

    python test_e2e.py

Creates synthetic audio, converts it, and asserts on the results: originals
deleted only on success, dedup, subfolder preservation, cover-art handling,
and the batch surviving a failing file.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "hiyo_convert", Path(__file__).with_name("hiyo-convert.py")
)
hc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hc)

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def make_audio(path, seconds=1, freq=440, sample_rate=None, channels=None):
    """Synthesize a sine tone. The codec follows the extension: ffmpeg refuses
    to put pcm_s16le in a .flac container, so encode per extension."""
    codec = {".flac": "flac", ".ogg": "libvorbis", ".opus": "libopus",
             ".mp3": "libmp3lame", ".m4a": "aac"}.get(path.suffix.lower(), "pcm_s16le")
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}"]
    if channels:
        cmd += ["-ac", str(channels)]
    if sample_rate:
        cmd += ["-ar", str(sample_rate)]
    cmd += ["-c:a", codec, str(path)]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def make_m4a_with_cover(path):
    """An m4a carrying cover art. ffmpeg fails to mux this to mp3 unless the
    audio stream is mapped explicitly."""
    cover = path.with_suffix(".png")
    subprocess.run(
        [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=red:s=32x32:d=1", "-frames:v", "1", str(cover)],
        check=True, capture_output=True,
    )
    subprocess.run(
        [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-i", str(cover), "-map", "0:a", "-map", "1:v",
         "-c:a", "aac", "-c:v", "png", "-disposition:v:0", "attached_pic",
         "-movflags", "+faststart", str(path)],
        check=True, capture_output=True,
    )
    return path


def write_garbage(path):
    path.write_bytes(b"\x00" * 2048)
    return path


@unittest.skipUnless(FFMPEG, "ffmpeg not installed")
class TestConvertFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        hc.L = hc.LANG["en"]

    def tearDown(self):
        self.tmp.cleanup()

    def _info(self, path):
        if not FFPROBE:
            return {}
        r = subprocess.run(
            [FFPROBE, "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        return json.loads(r.stdout or "{}")

    def test_converts_and_deletes_original(self):
        src = make_audio(self.root / "a.wav", freq=440)
        dst = self.root / "a.mp3"
        s = hc.Settings(quality=8, keep=False)
        status, _, orig, new, _ = hc.convert_file(src, dst, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok")
        self.assertTrue(dst.exists())
        self.assertFalse(src.exists(), "original must be deleted on success")
        self.assertGreater(orig, 0, "original size must be measured before deletion")
        self.assertGreater(new, 0)
        info = self._info(dst)
        if info:
            self.assertEqual(info["format"]["format_name"], "mp3")

    def test_keeps_original_by_default(self):
        src = make_audio(self.root / "kd.wav")
        s = hc.Settings(quality=8)
        status, _, _, _, detail = hc.convert_file(src, self.root / "kd.mp3",
                                                  "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok", detail)
        self.assertTrue(src.exists(), "deleting originals must be opt-in")

    def test_keep_preserves_original(self):
        src = make_audio(self.root / "b.wav")
        s = hc.Settings(quality=8, keep=True)
        status, _, _, _, _ = hc.convert_file(src, self.root / "b.mp3",
                                             "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok")
        self.assertTrue(src.exists())

    def test_size_comparison_is_not_zero(self):
        """Regression: orig_size was read after unlink, so it was always 0 and
        the before/after size report never rendered."""
        src = make_audio(self.root / "c.wav")
        s = hc.Settings(quality=8)
        _, _, orig, new, _ = hc.convert_file(src, self.root / "c.mp3",
                                             "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertGreater(orig, 0)
        self.assertGreater(new, 0)

    def test_failed_convert_keeps_original(self):
        bad = write_garbage(self.root / "bad.mp3")
        dst = self.root / "bad.ogg"
        s = hc.Settings(quality=5)
        status, _, _, _, detail = hc.convert_file(bad, dst, "libvorbis", hc.CODECS[".ogg"], s)
        self.assertEqual(status, "fail")
        self.assertTrue(bad.exists(), "original must survive a failed convert")
        self.assertTrue(detail, "failure must carry a reason for the log")

    def test_cover_art_m4a_converts(self):
        """Regression: cover art mapped as video and the mp3 muxer rejected it."""
        src = make_m4a_with_cover(self.root / "art.m4a")
        dst = self.root / "art.mp3"
        s = hc.Settings(quality=8)
        status, _, _, _, detail = hc.convert_file(src, dst, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok", detail)

    def test_lossless_targets(self):
        for ext in (".flac", ".wav", ".alac"):
            with self.subTest(ext=ext):
                src = make_audio(self.root / f"l{ext}.wav")
                info = hc.CODECS[ext]
                s = hc.Settings(quality=10, force=True)
                status, _, _, _, detail = hc.convert_file(src, self.root / f"out{ext}",
                                                         info["codec"], info, s)
                self.assertEqual(status, "ok", detail)

    def test_alac_uses_a_valid_container(self):
        """Regression: .alac is not an mp4 family extension, so ffmpeg refused
        it with 'Unable to choose an output format'. ALAC ships in .m4a."""
        src = make_audio(self.root / "alac_src.wav")
        info = hc.CODECS[".alac"]
        dst = self.root / "alac_out.alac"
        status, _, _, _, detail = hc.convert_file(src, dst, info["codec"], info,
                                                  hc.Settings(quality=10))
        self.assertEqual(status, "ok", detail)
        self.assertTrue(dst.exists())
        info_json = self._info(dst)
        if info_json:
            self.assertEqual(info_json["format"]["format_name"], "mov,mp4,m4a,3gp,3g2,mj2")

    def test_sample_rate_clamp_produces_valid_file(self):
        src = make_audio(self.root / "sr.wav")
        s = hc.Settings(quality=8, sample_rate=192000)
        dst = self.root / "sr.mp3"
        status, _, _, _, detail = hc.convert_file(src, dst, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok", detail)
        info = self._info(dst)
        if info and info.get("streams"):
            self.assertLessEqual(int(info["streams"][0]["sample_rate"]), 48000)

    def test_mono_downmix(self):
        src = make_audio(self.root / "mono.wav")
        s = hc.Settings(quality=8, channels=1)
        dst = self.root / "mono.mp3"
        status, _, _, _, detail = hc.convert_file(src, dst, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok", detail)
        info = self._info(dst)
        if info and info.get("streams"):
            self.assertEqual(info["streams"][0]["channels"], 1)

    def test_normalize_runs(self):
        src = make_audio(self.root / "n.wav")
        s = hc.Settings(quality=8, normalize=True)
        status, _, _, _, detail = hc.convert_file(src, self.root / "n.mp3",
                                                  "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "ok", detail)
        info = self._info(self.root / "n.mp3")
        if info and info.get("streams"):
            # loudnorm upsamples to 192 kHz internally; -ar must pin it back
            self.assertEqual(int(info["streams"][0]["sample_rate"]), 44100)

    def test_normalize_flac_does_not_upsample(self):
        src = make_audio(self.root / "nf.wav")
        s = hc.Settings(quality=8, normalize=True)
        info = hc.CODECS[".flac"]
        status, _, _, _, detail = hc.convert_file(src, self.root / "nf.flac",
                                                  info["codec"], info, s)
        self.assertEqual(status, "ok", detail)
        meta = self._info(self.root / "nf.flac")
        if meta and meta.get("streams"):
            self.assertEqual(int(meta["streams"][0]["sample_rate"]), 44100)

    def test_opus_accepts_44100_request(self):
        """Regression: libopus only takes 8/12/16/24/48 kHz."""
        src = make_audio(self.root / "op.wav")
        s = hc.Settings(quality=8, sample_rate=44100)
        info = hc.CODECS[".opus"]
        dst = self.root / "op.opus"
        status, _, _, _, detail = hc.convert_file(src, dst, info["codec"], info, s)
        self.assertEqual(status, "ok", detail)
        meta = self._info(dst)
        if meta and meta.get("streams"):
            self.assertEqual(int(meta["streams"][0]["sample_rate"]), 48000)

    def test_wma_accepts_96k_multichannel_source(self):
        """Regression: wmav2 rejects >48 kHz and more than 2 channels, with or
        without loudnorm's internal 192 kHz upsample."""
        for normalize in (False, True):
            with self.subTest(normalize=normalize):
                tag = "n" if normalize else "p"
                src = make_audio(self.root / f"hi_{tag}.wav",
                                 sample_rate=96000, channels=6)
                s = hc.Settings(quality=8, normalize=normalize)
                info = hc.CODECS[".wma"]
                dst = self.root / f"hi_{tag}.wma"
                status, _, _, _, detail = hc.convert_file(src, dst, info["codec"], info, s)
                self.assertEqual(status, "ok", detail)
                meta = self._info(dst)
                if meta and meta.get("streams"):
                    stream = meta["streams"][0]
                    self.assertLessEqual(int(stream["sample_rate"]), 48000)
                    self.assertLessEqual(int(stream["channels"]), 2)

    def test_mp2_target(self):
        src = make_audio(self.root / "m2.wav")
        s = hc.Settings(quality=8)
        info = hc.CODECS[".mp2"]
        dst = self.root / "m2.mp2"
        status, _, _, _, detail = hc.convert_file(src, dst, info["codec"], info, s)
        self.assertEqual(status, "ok", detail)
        self.assertTrue(dst.exists())

    def test_every_target_codec_converts_at_max_quality(self):
        """Catch encoder range bugs (Opus rejected 263 kbps, for example)."""
        for ext, info in hc.CODECS.items():
            with self.subTest(ext=ext):
                src = make_audio(self.root / f"all_{ext.lstrip('.')}.flac")
                s = hc.Settings(quality=10, force=True)
                dst = self.root / f"all{ext}"
                status, _, _, _, detail = hc.convert_file(src, dst, info["codec"], info, s)
                self.assertEqual(status, "ok", detail)
                self.assertTrue(dst.exists())

    def test_same_path_is_skipped(self):
        src = make_audio(self.root / "same.wav")
        s = hc.Settings(quality=8)
        status, _, _, _, _ = hc.convert_file(src, src, "pcm_s16le", hc.CODECS[".wav"], s)
        self.assertEqual(status, "skip")

    def test_existing_destination_is_skipped(self):
        src = make_audio(self.root / "e.wav")
        dst = self.root / "e.mp3"
        dst.write_bytes(b"already here")
        s = hc.Settings(quality=8)
        status, _, _, _, _ = hc.convert_file(src, dst, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(status, "skip")
        self.assertEqual(dst.read_bytes(), b"already here")


@unittest.skipUnless(FFMPEG, "ffmpeg not installed")
class TestRunBatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_cwd = Path.cwd()
        # run_batch writes hiyo-convert_errors.log into cwd; keep that inside
        # the temp dir so the repo stays clean.
        os.chdir(self.root)
        hc.L = hc.LANG["en"]

    def tearDown(self):
        os.chdir(self._old_cwd)
        self.tmp.cleanup()

    def test_batch_converts_all(self):
        for i in range(4):
            make_audio(self.root / f"t{i}.wav", freq=300 + i * 50)
        files = hc.collect_files([self.root], None)
        s = hc.Settings(quality=7)
        jobs = [(f, hc.get_output_path(f, ".mp3", s, self.root), f.stem) for f in files]
        summary = hc.run_batch(jobs, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(summary["ok"], 4)
        self.assertEqual(summary["fail"], 0)
        self.assertFalse(summary["interrupted"])

    def test_bad_file_does_not_kill_batch(self):
        """Regression: f.result() re-raised, so one failure aborted every
        remaining file in the batch."""
        for i in range(3):
            make_audio(self.root / f"g{i}.wav")
        write_garbage(self.root / "broken.mp3")
        files = hc.collect_files([self.root], None)
        s = hc.Settings(quality=7)
        jobs = [(f, hc.get_output_path(f, ".ogg", s, self.root), f.stem) for f in files]
        summary = hc.run_batch(jobs, "libvorbis", hc.CODECS[".ogg"], s)
        self.assertEqual(summary["ok"], 3)
        self.assertEqual(summary["fail"], 1)
        self.assertTrue(len(summary["errors"]) == 1)
        self.assertTrue(summary["errors"][0][1], "error detail must be recorded")

    def test_nested_dirs_convert_each_file_once(self):
        """Regression: Album and Album/Disc1 both selected converted every
        track twice, racing two ffmpeg processes onto one destination."""
        album = self.root / "Album"
        (album / "Disc1").mkdir(parents=True)
        (album / "Disc2").mkdir(parents=True)
        make_audio(album / "Disc1" / "a.wav")
        make_audio(album / "Disc2" / "b.wav")
        dirs = [album, album / "Disc1", album / "Disc2"]
        files = hc.collect_files(dirs, None)
        self.assertEqual(len(files), 2)
        s = hc.Settings(quality=7)
        jobs = [(f, hc.get_output_path(f, ".mp3", s, self.root), f.stem) for f in files]
        summary = hc.run_batch(jobs, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(summary["ok"], 2)
        # No _1 suffixes means no second, racing conversion happened.
        produced = sorted(p.name for p in album.rglob("*.mp3"))
        self.assertEqual(produced, ["a.mp3", "b.mp3"])

    def test_output_subfolders_preserved(self):
        album = self.root / "Album" / "Disc1"
        album.mkdir(parents=True)
        make_audio(album / "deep.wav")
        out = self.root / "out"
        s = hc.Settings(quality=7, output_dir=out)
        files = hc.collect_files([self.root], None)
        jobs = [(f, hc.get_output_path(f, ".mp3", s, self.root), f.stem) for f in files]
        hc.run_batch(jobs, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertTrue((out / "Album" / "Disc1" / "deep.mp3").exists())

    def test_size_totals_reported(self):
        for i in range(2):
            make_audio(self.root / f"s{i}.wav")
        files = hc.collect_files([self.root], None)
        s = hc.Settings(quality=7)
        jobs = [(f, hc.get_output_path(f, ".mp3", s, self.root), f.stem) for f in files]
        summary = hc.run_batch(jobs, "libmp3lame", hc.CODECS[".mp3"], s)
        self.assertEqual(summary["ok"], 2)
        self.assertGreater(summary["elapsed"], 0)


@unittest.skipUnless(FFMPEG, "ffmpeg not installed")
class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "in"
        self.src.mkdir()
        hc.L = hc.LANG["en"]

    def tearDown(self):
        self.tmp.cleanup()

    def _env(self):
        """Isolate saved settings: a developer's real config.json must not
        change what these tests convert or delete."""
        env = dict(os.environ)
        env["APPDATA"] = str(self.root / "appdata")
        env["XDG_CONFIG_HOME"] = str(self.root / "xdg")
        return env

    def _run(self, *argv):
        # The CLI emits UTF-8 box drawing; this host's default codec is cp1252.
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("hiyo-convert.py")), *argv],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=self.tmp.name, stdin=subprocess.DEVNULL, env=self._env(),
        )

    def test_dry_run_changes_nothing(self):
        make_audio(self.src / "d.wav")
        r = self._run(str(self.src), "--to", "mp3", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.src / "d.wav").exists())
        self.assertFalse((self.src / "d.mp3").exists())
        self.assertIn("d.wav", r.stdout)

    def test_dry_run_does_not_wait_for_stdin(self):
        """Regression: preview() cleared the screen and waited for Enter even
        in CLI mode."""
        make_audio(self.src / "dr.wav")
        p = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("hiyo-convert.py")),
             str(self.src), "--to", "mp3", "--dry-run"],
            cwd=self.tmp.name, env=self._env(), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            p.wait(timeout=60)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        out = p.stdout.read()
        p.stdin.close()
        p.stdout.close()
        p.stderr.close()
        self.assertEqual(p.returncode, 0)
        self.assertIn("dr.wav", out)

    def test_real_run_keeps_by_default(self):
        make_audio(self.src / "rk.wav")
        r = self._run(str(self.src), "--to", "mp3", "-q", "8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.src / "rk.mp3").exists())
        self.assertTrue((self.src / "rk.wav").exists())

    def test_delete_originals_flag(self):
        make_audio(self.src / "r.wav")
        r = self._run(str(self.src), "--to", "mp3", "-q", "8", "--delete-originals")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.src / "r.mp3").exists())
        self.assertFalse((self.src / "r.wav").exists())

    def test_keep_flag(self):
        make_audio(self.src / "k.wav")
        r = self._run(str(self.src), "--to", "mp3", "--keep")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.src / "k.wav").exists())

    def test_uppercase_target_is_accepted(self):
        make_audio(self.src / "up.wav")
        r = self._run(str(self.src), "--to", "MP3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.src / "up.mp3").exists())

    def test_zero_threads_exits_2(self):
        make_audio(self.src / "z.wav")
        r = self._run(str(self.src), "--to", "mp3", "-j", "0")
        self.assertEqual(r.returncode, 2)

    def test_src_filter(self):
        make_audio(self.src / "only.wav")
        make_audio(self.src / "skipme.flac")
        r = self._run(str(self.src), "--to", "mp3", "--src", ".wav")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.src / "only.mp3").exists())
        self.assertTrue((self.src / "skipme.flac").exists())

    def test_out_dir(self):
        make_audio(self.src / "o.wav")
        out = self.root / "out"
        r = self._run(str(self.src), "--to", "ogg", "-o", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((out / "o.ogg").exists())

    def test_unknown_target_exits_2(self):
        r = self._run(str(self.src), "--to", "wobble")
        self.assertEqual(r.returncode, 2)

    def test_missing_path_exits_2(self):
        r = self._run(str(self.root / "nope"), "--to", "mp3")
        self.assertEqual(r.returncode, 2)

    def test_failure_exits_1(self):
        write_garbage(self.src / "bad.mp3")
        r = self._run(str(self.src), "--to", "ogg")
        self.assertEqual(r.returncode, 1)
        self.assertTrue((self.src / "bad.mp3").exists())

    def test_config_prints_json(self):
        r = self._run("--config")
        self.assertEqual(r.returncode, 0, r.stderr)
        json.loads(r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
