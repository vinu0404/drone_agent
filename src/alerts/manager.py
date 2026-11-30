from common.data_model import PaginationResponse
from common.errors import NotFoundError
from common.logger import logger, tracer
from alerts.db_models import AlertFilter, AlertModelService
from alerts.models.schemas import AlertListRequest, AlertListResponse, AlertResponse
from exceptions.db import RecordNotFoundException


class AlertNotFoundError(NotFoundError):
    error_code = "ALERT_NOT_FOUND"


class AlertServiceManager:
    def __init__(self, alerts: AlertModelService):
        self.alerts = alerts

    def list_all(self, req: AlertListRequest) -> AlertListResponse:
        with tracer.start_as_current_span("AlertServiceManager.list_all"):
            flt = AlertFilter(req.mission_id, req.status, req.severity, req.rule_id, req.start, req.end)
            items, total = self.alerts.list_filtered(flt, req.offset, req.page_size)
            return AlertListResponse(
                items=[AlertResponse.model_validate(a) for a in items],
                pagination=PaginationResponse.build(req.page, req.page_size, total),
            )

    def acknowledge(self, alert_id: int) -> AlertResponse:
        with tracer.start_as_current_span("AlertServiceManager.acknowledge"):
            try:
                alert = self.alerts.acknowledge(alert_id)
            except RecordNotFoundException as e:
                raise AlertNotFoundError("Alert not found") from e
            logger.info("Alert %s acknowledged", alert_id)
            return AlertResponse.model_validate(alert)
