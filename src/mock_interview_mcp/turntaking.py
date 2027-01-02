"""When to check in on a candidate who has gone quiet while sketching.

The caller owns the clock: every method takes a monotonic `now` in seconds. The browser reports
the candidate's mic at least once a second (`observe_speech`), silent reports being heartbeats,
and each canvas edit (`observe_edit`). The caller calls `pause()` while the interviewer speaks or
the browser disconnects; the next mic report resumes with a fresh silence clock. `tick` returns
the check-in text at most once until the candidate speaks again; delivering it is the caller's job.
"""

CHECK_IN = "How’s the sketch coming along?"
QUIET_S = 12.0  # candidate silence before a check-in
EDIT_WINDOW_S = 3.0  # an edit this recent means they are still sketching
STALE_S = 3.0  # a mic report older than this means the mic state is unknown


class TurnTaking:
    def __init__(self) -> None:
        self._heard: float | None = None  # last mic report; None when never heard or paused
        self._quiet_since: float | None = None  # None while the candidate speaks
        self._last_edit: float | None = None
        self._armed = True

    def _fresh(self, now: float) -> bool:
        return self._heard is not None and now - self._heard <= STALE_S

    def observe_speech(self, speaking: bool, now: float) -> None:
        if speaking:
            self._quiet_since = None
            self._armed = True
        elif self._quiet_since is None or not self._fresh(now):
            self._quiet_since = now  # first report, speech ended, or resuming after a gap
        self._heard = now

    def observe_edit(self, now: float) -> None:
        self._last_edit = now

    def tick(self, now: float) -> str | None:
        if (
            self._armed
            and self._fresh(now)
            and self._quiet_since is not None
            and now - self._quiet_since >= QUIET_S
            and self._last_edit is not None
            and now - self._last_edit <= EDIT_WINDOW_S
        ):
            self._armed = False
            return CHECK_IN
        return None

    def pause(self) -> None:
        self._heard = None
