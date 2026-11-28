import pytest
from conftest import FakeClock

from simtouch import Timeline, ease_in_out, linear, path


def test_easing_endpoints_and_midpoint():
    for easing in (linear, ease_in_out):
        assert (easing(0), easing(0.5), easing(1)) == (0, 0.5, 1)
    assert ease_in_out(0.25) == 0.15625


def test_path_ticks_at_the_rate_and_ends_on_the_last_point():
    points = list(path([(0, 0), (1, 0.5)], 0.5, rate=8, easing=linear))
    assert points == [(0.25, 0.125), (0.5, 0.25), (0.75, 0.375), (1.0, 0.5)]
    assert len(list(path([(0, 0), (1, 1)], 0.24))) == 29


def test_path_eases_over_the_whole_polyline_by_distance():
    # the first leg is a quarter of the distance
    points = list(path([(0, 0), (0.25, 0), (0.25, 0.75)], 1, rate=4, easing=linear))
    assert points == [(0.25, 0), (0.25, 0.25), (0.25, 0.5), (0.25, 0.75)]
    eased = list(path([(0, 0), (1, 0)], 1, rate=4))
    assert [x for x, _ in eased] == [0.15625, 0.5, 0.84375, 1.0]


def test_path_between_equal_points_holds_still():
    assert list(path([(0.5, 0.5), (0.5, 0.5)], 0.5, rate=4)) == [(0.5, 0.5)] * 2


def test_path_always_has_the_final_point():
    assert list(path([(0, 0), (1, 1)], 0)) == [(1.0, 1.0)]


@pytest.mark.parametrize("args", [([(0, 0)], 1), ([(0, 0), (1, 1)], -1), ([(0, 0), (1, 1)], 1, 0)])
def test_path_rejects_bad_arguments(args):
    with pytest.raises(ValueError):
        path(*args)


def test_timeline_runs_steps_in_time_order():
    clock, log = FakeClock(), []
    timeline = Timeline(clock)
    timeline.at(0.05, lambda: log.append(("pen", clock.time)))
    timeline.at(0, lambda: log.append(("finger", clock.time)))
    timeline.at(0.05, lambda: log.append(("second at 50 ms", clock.time)))
    timeline.run()

    assert [name for name, _ in log] == ["finger", "pen", "second at 50 ms"]
    assert [time for _, time in log] == pytest.approx([100, 100.05, 100.05])


def test_timeline_deadlines_do_not_drift():
    clock, times = FakeClock(), []
    timeline = Timeline(clock)

    def slow_step(_):
        times.append(clock.time - 100)
        clock.time += 0.03

    timeline.follow(0, range(5), slow_step, rate=10)
    timeline.run()

    # fixed sleeps would add 30 ms to every tick
    assert times == pytest.approx([0, 0.1, 0.2, 0.3, 0.4])


def test_timeline_catches_up_after_a_stall():
    clock, times = FakeClock(), []
    timeline = Timeline(clock)

    def step(value):
        times.append(clock.time - 100)
        if value == 0:
            clock.time += 0.25

    timeline.follow(0, range(5), step, rate=10)
    timeline.run()

    # late steps run at once, and the schedule resumes on its original ticks
    assert times == pytest.approx([0, 0.25, 0.25, 0.3, 0.4])


def test_timeline_survives_early_wakeups():
    class Early(FakeClock):
        def sleep(self, seconds):
            super().sleep(seconds / 2 if seconds > 0.001 else seconds)

    clock, times = Early(), []
    timeline = Timeline(clock)
    timeline.at(1, lambda: times.append(clock.time - 100))
    timeline.run()
    assert times == pytest.approx([1])


def test_follow_returns_where_the_next_part_begins_and_run_waits_for_it():
    clock = FakeClock()
    timeline = Timeline(clock)
    assert timeline.follow(0.05, range(4), lambda _: None, rate=8) == pytest.approx(0.55)
    timeline.run()
    assert clock.time == pytest.approx(100.55)


def test_negative_times_are_refused():
    with pytest.raises(ValueError):
        Timeline().at(-1, lambda: None)
