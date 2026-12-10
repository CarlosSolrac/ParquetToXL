"""Which of a run's optional hashing passes are performed.

A run can hash the same rows up to five times. Two of those passes are what the proof rests on and
are not switchable:

* the **converted-frame digest** written to the sidecar, which is what the whole source is
  expected to hash to; and
* the **read-back digest** verification takes of every sheet, which is what checks the workbooks.

The other three are switchable, because hashing dominates a run's cost -- about 85% of it,
measured over a million rows -- and these three either duplicate a mandatory pass or feed nothing:

* ``source`` digests the frame as read, before conversion, into the sidecar. Nothing reads it.
* ``fragments`` digests every sheet while it is still in memory, into the manifest. Verification
  compares each sheet read back against it, which is what localizes a failure to one sheet and
  catches rows that reached the wrong sheet. Without it, the read-back digests are recorded
  instead and only their sum is checked against the whole.
* ``whole`` digests the arranged converted frame into the manifest. The digest is independent of
  row order, so it always equals the sidecar's converted-frame digest; without it, that digest is
  copied instead.

The defaults are the production setting. Tests that want every pass switch them back on.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["HashPasses"]


@dataclass(frozen=True, slots=True)
class HashPasses:
    """The optional hashing passes a run performs.

    Attributes:
        source: Digest the source frame as read into the sidecar. Off in production: nothing
            reads it.
        fragments: Digest every sheet at write time into the manifest. On in production: it is
            what localizes a failed verification to one sheet.
        whole: Digest the arranged converted frame at write time for the manifest. Off in
            production: it always equals the sidecar's converted-frame digest, which is used
            instead.
    """

    source: bool = False
    fragments: bool = True
    whole: bool = False

    @classmethod
    def every(cls) -> HashPasses:
        """Return the setting with every optional pass performed."""
        return cls(source=True, fragments=True, whole=True)
