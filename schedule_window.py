from datetime import timedelta

WEEKS_AHEAD = 8
TRIAL_ENABLED = False
FORWARD_ONLY_CARRIERS = frozenset({
    "EVERGREEN", "HAPAG", "MAERSK", "MSC", "ONE", "OOCL", "WANHAI", "YANGMING",
})
UNKNOWN_COVERAGE_CARRIERS = frozenset({"OOCL", "WANHAI"})


def request_window(today, weeks_back, weeks_ahead):
    if TRIAL_ENABLED:
        weeks_ahead = WEEKS_AHEAD
    return today - timedelta(weeks=weeks_back), today + timedelta(weeks=weeks_ahead)


def forward_bounds(today):
    return today, today + timedelta(weeks=WEEKS_AHEAD)
