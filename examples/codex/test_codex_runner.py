import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from codex_runner import run, summary


class AdapterTest(unittest.TestCase):
    def test_resume_and_usage(self):
        calls = []

        def boxed(args, work, env, stream, seconds, gate):
            self.assertTrue(gate)
            self.assertTrue(0 < seconds <= 7200)
            calls.append(args)
            if len(calls) == 1:
                print('{"type":"thread.started","thread_id":"abc"}', file=stream)
            else:
                self.assertEqual(args[2], "resume")
                self.assertEqual(args[-2:], ["abc", "continue"])
                (work / "CLAIM.json").write_text("{}")
            usage = dict(input_tokens=60, cached_input_tokens=50, output_tokens=2)
            print(json.dumps(dict(type="turn.completed", usage=usage)), file=stream)
            return 0

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir()
            result = run(boxed, work, {}, root / "events", "model", 2,
                         "initial", lambda seconds: "continue")
            self.assertEqual(result["ended"], "submitted")
            self.assertEqual(result["usage"], dict(input_tokens=120,
                                                   cached_input_tokens=100,
                                                   output_tokens=4))

    def test_incomplete_event(self):
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "events"
            log.write_text('diagnostic\\n{"type":')
            self.assertEqual(summary(log), (None, None))


if __name__ == "__main__":
    unittest.main()
