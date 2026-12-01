"""Server-rendered dashboard (Jinja2 + one stylesheet + vanilla JS). Pages render the first
view from the managers; live parts use the JSON API and the SSE stream."""

import time

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from common.errors import NotFoundError
from common.site import Site
from missions.models.request import MissionListRequest

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))


def site_map(site: Site, width: int = 420, height: int = 300, pad: int = 12) -> dict:
    """Zone polygons projected to SVG coordinates (north up), for the live map."""
    lats = [p[0] for p in site.geofence]
    lons = [p[1] for p in site.geofence]
    lat_min, lat_max, lon_min, lon_max = min(lats), max(lats), min(lons), max(lons)
    sx = (width - 2 * pad) / (lon_max - lon_min)
    sy = (height - 2 * pad) / (lat_max - lat_min)

    def xy(lat: float, lon: float) -> tuple[float, float]:
        return round(pad + (lon - lon_min) * sx, 1), round(pad + (lat_max - lat) * sy, 1)

    zones = []
    for z in site.zones:
        pts = [xy(*p) for p in z.polygon]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        zones.append({"id": z.id, "name": z.name, "restricted": z.restricted,
                      "points": " ".join(f"{x},{y}" for x, y in pts), "cx": round(cx, 1), "cy": round(cy, 1)})
    return {"width": width, "height": height, "zones": zones,
            "transform": {"lat_max": lat_max, "lon_min": lon_min, "sx": sx, "sy": sy, "pad": pad}}


ASSET_VERSION = str(int(time.time()))  # cache-buster: browsers refetch CSS/JS after each deploy


class DashboardController:
    def __init__(self, container, scenarios_dir: Path):
        self.c = container
        self.scenarios_dir = scenarios_dir

    def _render(self, request: Request, name: str, **ctx) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"site": self.c.site, "page": name.split(".")[0], "v": ASSET_VERSION, **ctx})

    def prepare(self, router: APIRouter) -> None:
        @router.get("/", response_class=HTMLResponse, include_in_schema=False)
        def home(request: Request):
            missions = self.c.missions.list_all(MissionListRequest(page=1, page_size=20)).items
            scenarios = sorted(p.name for p in self.scenarios_dir.glob("*.txt")) if self.scenarios_dir.is_dir() else []
            bundles = sorted(p.parent.name for p in (self.c.settings.data_dir / "bundles").glob("*/manifest.json")) \
                if (self.c.settings.data_dir / "bundles").is_dir() else []
            return self._render(request, "home.html", missions=missions, scenarios=scenarios, bundles=bundles)

        @router.get("/scenarios/{name}", include_in_schema=False)
        def scenario_text(name: str):
            path = (self.scenarios_dir / name).resolve()
            if path.parent != self.scenarios_dir.resolve() or path.suffix != ".txt" or not path.is_file():
                raise NotFoundError("Scenario not found")
            return {"name": name, "text": path.read_text()}

        @router.get("/missions/{mission_id}", response_class=HTMLResponse, include_in_schema=False)
        def live(request: Request, mission_id: int):
            mission = self.c.missions.get(mission_id)
            return self._render(request, "live.html", mission=mission, map=site_map(self.c.site))

        @router.get("/alerts", response_class=HTMLResponse, include_in_schema=False)
        def alerts(request: Request):
            return self._render(request, "alerts.html")

        @router.get("/search", response_class=HTMLResponse, include_in_schema=False)
        def search(request: Request):
            return self._render(request, "search.html")

        @router.get("/entities", response_class=HTMLResponse, include_in_schema=False)
        def entities(request: Request):
            return self._render(request, "entities.html")

        @router.get("/rules", response_class=HTMLResponse, include_in_schema=False)
        def rules(request: Request):
            policy_path = self.c.settings.rules_path.parent / "security_policy.md"
            policy = policy_path.read_text() if policy_path.is_file() else ""
            return self._render(request, "rules.html", policy=policy)

        @router.get("/chat", response_class=HTMLResponse, include_in_schema=False)
        def chat(request: Request, mission_id: int | None = None):
            return self._render(request, "chat.html", mission_id=mission_id)
