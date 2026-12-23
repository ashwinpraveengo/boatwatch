"""The detector: one SensorMonitor per catalogued sensor.

The detector only consumes stored readings and the clock. It has no access to
the simulator or to which fault was injected; every verdict is inferred from
the telemetry itself.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime

from app.detection.monitor import SensorMonitor
from app.detection.types import Assessment, Observation
from app.sensors import SensorSpec


class Detector:
    def __init__(self, specs: Mapping[str, SensorSpec], started_at: datetime, startup_grace_s: float) -> None:
        self.monitors = {sid: SensorMonitor(spec, started_at, startup_grace_s) for sid, spec in specs.items()}

    def observe_many(self, observations: Iterable[Observation]) -> None:
        # Within one batch, process each sensor's readings in measurement order
        # so the result does not depend on the order the sender packed them in.
        for obs in sorted(observations, key=lambda o: (o.sensor_id, o.recorded_at, o.reading_id)):
            self.monitors[obs.sensor_id].observe(obs)

    def count_duplicates(self, sensor_id: str, count: int) -> None:
        self.monitors[sensor_id].counters.duplicates += count

    def assess_all(self, now: datetime) -> list[Assessment]:
        return [m.assess(now) for m in self.monitors.values()]
