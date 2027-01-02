from mock_interview_mcp.turntaking import CHECK_IN, TurnTaking

# A fake monotonic clock: every call passes its own `now`, always in order.


def quiet(tt, start, end):
    """Silent mic heartbeats once a second from start to end inclusive."""
    for t in range(start, end + 1):
        tt.observe_speech(False, t)


def test_checks_in_at_silence_boundary_while_sketching():
    assert CHECK_IN == "How’s the sketch coming along?"

    tt = TurnTaking()
    quiet(tt, 0, 9)  # quiet starts at the first observation, t=0
    tt.observe_edit(9)
    quiet(tt, 10, 11)
    assert tt.tick(11.999) is None  # just short of 12 s quiet
    quiet(tt, 12, 12)
    assert tt.tick(12) == CHECK_IN  # exactly 12 s quiet, edit exactly 3 s ago

    # The edit window closes just past 3 s.
    tt = TurnTaking()
    quiet(tt, 0, 8)
    tt.observe_edit(8.999)
    quiet(tt, 9, 12)
    assert tt.tick(12) is None
    tt.observe_edit(12)
    assert tt.tick(12) == CHECK_IN

    # Several edit bursts: only one inside the window counts.
    tt = TurnTaking()
    quiet(tt, 0, 1)
    for t in (1, 1.5):
        tt.observe_edit(t)
    quiet(tt, 2, 5)
    for t in (5, 5.2):
        tt.observe_edit(t)
    quiet(tt, 6, 12)
    assert tt.tick(12) is None  # last burst 6.8 s ago
    quiet(tt, 13, 14)
    tt.observe_edit(14)
    quiet(tt, 15, 15)
    assert tt.tick(15) == CHECK_IN

    # Quiet starts when speech ends, not at the first report.
    tt = TurnTaking()
    tt.observe_speech(True, 0)
    tt.observe_speech(True, 1)
    quiet(tt, 2, 13)
    tt.observe_edit(13)
    assert tt.tick(13.999) is None
    quiet(tt, 14, 14)
    assert tt.tick(14) == CHECK_IN


def test_waits_when_idle_speaking_or_mic_unknown():
    # Silent but not sketching: wait.
    tt = TurnTaking()
    quiet(tt, 0, 30)
    assert tt.tick(30) is None

    # Sketching but talking: wait.
    tt = TurnTaking()
    for t in range(31):
        tt.observe_speech(True, t)
        tt.observe_edit(t)
    assert tt.tick(30) is None

    # No mic report ever: unknown, wait.
    tt = TurnTaking()
    tt.observe_edit(29)
    assert tt.tick(30) is None

    # A report exactly 3 s old is still fresh.
    tt = TurnTaking()
    quiet(tt, 0, 10)
    tt.observe_edit(12)
    assert tt.tick(13) == CHECK_IN

    # A report 3.001 s old is stale, and the next report starts a fresh silence clock.
    tt = TurnTaking()
    quiet(tt, 0, 9)
    tt.observe_edit(12)
    assert tt.tick(12.001) is None
    quiet(tt, 13, 24)
    tt.observe_edit(24)
    assert tt.tick(24.999) is None
    quiet(tt, 25, 25)
    assert tt.tick(25) == CHECK_IN

    # Disconnect pauses observation until the next report, which restarts the clock.
    tt = TurnTaking()
    quiet(tt, 0, 11)
    tt.observe_edit(11)
    tt.pause()
    assert tt.tick(12) is None
    quiet(tt, 20, 31)
    tt.observe_edit(31)
    assert tt.tick(31.999) is None
    quiet(tt, 32, 32)
    assert tt.tick(32) == CHECK_IN

    # Interviewer speech pauses it the same way, even mid-quiet.
    tt = TurnTaking()
    quiet(tt, 0, 8)
    tt.pause()
    quiet(tt, 9, 20)
    tt.observe_edit(20)
    assert tt.tick(20.5) is None  # 11.5 s since resume, though 20.5 s since quiet began
    quiet(tt, 21, 21)
    assert tt.tick(21) == CHECK_IN


def test_check_in_once_until_speech_resumes():
    tt = TurnTaking()
    quiet(tt, 0, 12)
    tt.observe_edit(12)
    assert tt.tick(12) == CHECK_IN
    for t in range(13, 41):
        tt.observe_speech(False, t)
        tt.observe_edit(t)
        assert tt.tick(t) is None

    # A pause and resume restarts the clock but does not rearm.
    tt.pause()
    for t in range(41, 61):
        tt.observe_speech(False, t)
        tt.observe_edit(t)
        assert tt.tick(t) is None

    # Candidate speech rearms; quiet restarts when it ends.
    tt.observe_speech(True, 61)
    quiet(tt, 62, 73)
    tt.observe_edit(73)
    assert tt.tick(73.999) is None
    quiet(tt, 74, 74)
    assert tt.tick(74) == CHECK_IN
    assert tt.tick(74) is None
