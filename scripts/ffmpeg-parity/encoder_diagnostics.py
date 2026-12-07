"""Produce bounded diagnostics for controlled, synthetic local media fixtures."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

# Only entire, recognized FFmpeg messages may be copied. No arbitrary child
# stderr, paths, command lines, pointer values, or env values reach the artifact.
ERROR_LINES = re.compile(
    rb"(?:Unknown encoder '(?:libshine|librav1e)'|"
    rb"Encoder \(codec (?:mp3|av1)\) not found|"
    rb"No such filter: '(?:sine|testsrc2)'|"
    rb"Error while opening encoder(?: - maybe incorrect parameters such as bit_rate, rate, width or height\.?)?|"
    rb"Error submitting audio frame to the encoder|Error submitting video frame to the encoder|"
    rb"Error while encoding a frame|Error sending frames to consumers|"
    rb"Error initializing output stream (?:0:0)?(?: -- Error while opening encoder for output stream #0:0 - maybe incorrect parameters such as bit_rate, rate, width or height)?|"
    rb"Invalid data found when processing input|Invalid argument|"
    rb"Function not implemented|Error while filtering: (?:Invalid argument|Function not implemented)|"
    rb"Could not open encoder before EOF|Nothing was written into output file, because at least one of its streams received no packets\.|"
    rb"(?:Invalid|Unsupported) (?:sample rate|sampling rate|channel layout|number of channels|bitrate|pixel format|frame size|speed)[.!]?|"
    rb"invalid configuration|Header missing|"
    rb"Value -?[0-9]{1,3}\.[0-9]{6} for parameter 'speed' out of range \[-?[0-9]{1,3} - -?[0-9]{1,3}\]|"
    rb"Error setting option speed to value -?[0-9]{1,3}\.|"
    rb"Failed to configure output pad on Parsed_(?:sine|testsrc2)_0|"
    rb"Error parsing options for output file|Error initializing an internal SRT context|"
    rb"Requested output format 'ivf' is not known\.|"
    rb"Unable to choose an output format|Invalid audio stream\. Exactly one MP3 audio stream is required\.)"
)
PREFIX = re.compile(rb"^\[(?:(?:aost|vost|ost|af|vf)#0:0(?:/(?:libshine|librav1e))?|"
                    rb"libshine|librav1e|mp3|mp3float|av1|libdav1d|ivf|"
                    rb"out#0/(?:mp3|ivf)|in#0/(?:lavfi|mp3|ivf)|Parsed_sine_0|Parsed_testsrc2_0)"
                    rb"(?: @ 0x[0-9a-fA-F]{1,16})?\] ")
SUFFIX = re.compile(rb"^(Error (?:opening output files|opening input files|submitting a packet to the muxer|applying encoder options|sending frames to consumers)|"
                    rb"Error during encoding|Error while filtering): (Invalid argument|Invalid data found when processing input|"
                    rb"Function not implemented|Generic error in an external library|Numerical result out of range)$")
SIGNATURES = {
    "encoder_unavailable": rb"Unknown encoder|Encoder .* not found",
    "invalid_configuration": rb"invalid (?:configuration|sample|sampling|channel|bit.?rate|pixel|frame|speed)|unsupported|out of range",
    "encoder_initialization": rb"error while opening encoder|could not open encoder|failed to initialize",
    "invalid_bitstream": rb"header missing|invalid data found when processing input",
    "no_packets_written": rb"nothing was written into output file",
    "dependency_error": rb"generic error in an external library|function not implemented",
    "resource_exhausted": rb"out of memory|cannot allocate memory|no space left on device",
    "native_abort": rb"assertion .* failed|panicked at|segmentation fault",
}
LABELS = {label: re.compile(pattern, re.I) for label, pattern in SIGNATURES.items()}
CAP = 16384


def project(stderr):
    fragment = stderr[:CAP]
    exact = []
    omitted = 0
    for line in fragment.splitlines():
        line = line.strip()
        if not line:
            continue
        body = PREFIX.sub(b"", line, count=1)
        if ERROR_LINES.fullmatch(body) or SUFFIX.fullmatch(body):
            value = body.decode("ascii")
            if value not in exact and len(exact) < 12:
                exact.append(value)
        else:
            omitted += 1
    return {
        "stderrBytes": len(stderr), "stderrTruncated": len(stderr) > CAP,
        "safeErrorLines": exact, "unclassifiedLineCount": omitted,
        "errorClasses": sorted(label for label, pattern in LABELS.items() if pattern.search(fragment)),
    }


class EncoderFailure(Exception):
    """The complete public details have already been written safely."""


class Trace:
    def __init__(self, evidence, private_dir=None):
        self.path = evidence
        self.private = private_dir
        self.steps = []
        self.save()

    def save(self):
        if not self.path:
            return
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as handle:
            name = Path(handle.name)
            try:
                json.dump({"schemaVersion": 1, "steps": self.steps}, handle, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.replace(name, self.path)
            finally:
                name.unlink(missing_ok=True)

    def begin(self, stage, **data):
        row = {"step": stage, "status": "started", **data}
        self.steps.append(row)
        self.save()
        return row

    def end(self, row, status, **data):
        row.update(status=status, **data)
        self.save()

    def run(self, stage, executable, options, directory, filename, *, timeout=35):
        # The source-controlled argument list contains only static fixture
        # tokens. The actual executable path and scratch dir are never copied.
        role, binary = executable
        row = self.begin(stage, executable=role, arguments=options, timeoutSeconds=timeout)
        try:
            process = subprocess.run(
                [binary, *[str(directory / filename) if arg == f"FIXTURE/{filename}" else arg
                           for arg in options]],
                capture_output=True, timeout=timeout, env=self.env)
        except subprocess.TimeoutExpired as failure:
            self.failure(row, "timeout", failure.stderr or b"", None)
        except OSError as failure:
            self.failure(row, "exec_unavailable", b"", None, errno=failure.errno)
        if process.returncode or process.stderr.strip():
            reason = "nonzero_exit" if process.returncode else "unexpected_stderr"
            self.failure(row, reason, process.stderr, process.returncode)
        self.end(row, "passed", exitCode=process.returncode)
        return process.stdout

    def failure(self, row, reason, stderr, code, **extra):
        self.end(row, "failed", reason=reason, exitCode=code, **project(stderr), **extra)
        if self.private and stderr:
            # Local user opt-in only. This location is never a hosted artifact.
            with open(self.private / (row["step"] + ".stderr"), "xb", opener=_private) as log:
                log.write(stderr[:CAP])
        raise EncoderFailure(row["step"])

    def block(self, stage, dependency):
        self.steps.append({"step": stage, "status": "blocked", "dependency": dependency})
        self.save()


def _private(path, flags):
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)
