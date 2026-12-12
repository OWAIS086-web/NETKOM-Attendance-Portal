"""Site areas (geofences): is a shared location inside the employee's work site?

A site with latitude/longitude has a circular area of radius_m metres. Rules, when the
location check is on (WhatsApp):
  * the employee's own site has an area  -> the location must be inside it;
  * no own site (or it has no area)      -> inside any site's area is accepted, and that
                                            site is recorded; outside all of them is refused;
  * no site has an area at all           -> nothing to check, accepted.
A location shared from a phone can be faked with a fake-GPS app; this check stops the
casual case (checking in from home), not a determined cheat.
"""
import math

from sqlalchemy.orm import Session

from .db import Person, Site

EARTH_RADIUS_M = 6_371_000


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance in metres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def _result(ok, reason=None, site=None, dist=None):
    return {"ok": ok, "reason": reason, "site_id": site.id if site else None, "site": site.name if site else None,
            "distance_m": round(dist) if dist is not None else None}


def check(db: Session, person: Person, lat: float | None, lon: float | None, required: bool) -> dict:
    """{"ok", "reason" (location_required | outside_site), "site_id", "site", "distance_m"}"""
    fenced = [s for s in db.query(Site) if s.lat is not None and s.lon is not None]
    own = db.get(Site, person.site_id) if person.site_id else None
    has_point = lat is not None and lon is not None
    if not required:
        if has_point and own and own.lat is not None and own.lon is not None:
            return _result(True, site=own, dist=distance_m(lat, lon, own.lat, own.lon))
        return _result(True, site=own)
    if own is not None and own.lat is not None and own.lon is not None:
        if not has_point:
            return _result(False, "location_required", own)
        d = distance_m(lat, lon, own.lat, own.lon)
        return _result(d <= own.radius_m, None if d <= own.radius_m else "outside_site", own, d)
    if own is not None or not fenced:   # own site without an area: no location check (e.g. an office)
        return _result(True, site=own)
    if not has_point:
        return _result(False, "location_required")
    nearest = min(fenced, key=lambda s: distance_m(lat, lon, s.lat, s.lon))
    d = distance_m(lat, lon, nearest.lat, nearest.lon)
    return _result(d <= nearest.radius_m, None if d <= nearest.radius_m else "outside_site", nearest, d)
