from fastapi import APIRouter, Depends

from alerts.manager import AlertServiceManager
from alerts.models.schemas import AlertListRequest, AlertListResponse, AlertResponse
from common.logger import tracer


class AlertRestController:
    def __init__(self, service_manager: AlertServiceManager):
        self.service_manager = service_manager

    def prepare(self, router: APIRouter) -> None:
        @router.get("/alerts", response_model=AlertListResponse, tags=["alerts"])
        def list_alerts(req: AlertListRequest = Depends()):
            with tracer.start_as_current_span("AlertRestController.list_alerts"):
                return self.service_manager.list_all(req)

        @router.post("/alerts/{alert_id}/acknowledge", response_model=AlertResponse, tags=["alerts"])
        def acknowledge(alert_id: int):
            with tracer.start_as_current_span("AlertRestController.acknowledge"):
                return self.service_manager.acknowledge(alert_id)
