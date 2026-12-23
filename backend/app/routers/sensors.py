from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.deps import current_user, get_runtime
from app.errors import ApiError
from app.runtime import Runtime
from app.schemas import HistoryResponse, SensorsResponse
from app.sensors import SENSORS
from app.services import readings

router = APIRouter(tags=["sensors"], dependencies=[Depends(current_user)])


@router.get("/sensors", response_model=SensorsResponse)
async def list_sensors(runtime: Runtime = Depends(get_runtime)) -> SensorsResponse:
    """Latest value, its age and its state for each sensor."""
    return SensorsResponse(server_time=runtime.clock.now(), vessel=runtime.vessel, sensors=runtime.sensor_views())


@router.get("/sensors/{sensor_id}/history", response_model=HistoryResponse)
async def sensor_history(
    sensor_id: Annotated[str, Path(max_length=32)],
    seconds: Annotated[float, Query(ge=10, le=3600, description="Window length, ending now.")] = 120,
    points: Annotated[int, Query(ge=10, le=1000, description="Maximum number of buckets.")] = 240,
    runtime: Runtime = Depends(get_runtime),
) -> HistoryResponse:
    spec = SENSORS.get(sensor_id)
    if spec is None:
        raise ApiError(404, "unknown_sensor", f"Unknown sensor '{sensor_id}'. Known sensors: {', '.join(SENSORS)}.")
    async with runtime.session_factory() as session:
        return await readings.history(session, spec, runtime.clock.now(), seconds, points)
