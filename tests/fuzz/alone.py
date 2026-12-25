"""Try a single input without the fuzzer: python -m tests.fuzz.alone jpeg some/file

It may take 10 seconds and 1.5 GB of memory. That is generous for a file of a few kilobytes.
"""

import resource
import signal
import sys
from pathlib import Path

from tests.fuzz.targets import prepare, run

SECONDS = 10
BYTES = 1_500_000_000

if __name__ == "__main__":
    signal.alarm(SECONDS)
    used = int(Path("/proc/self/statm").read_text().split()[0]) * resource.getpagesize()
    resource.setrlimit(resource.RLIMIT_AS, (used + BYTES, used + BYTES))
    prepare()
    run(sys.argv[1], Path(sys.argv[2]).read_bytes())
