"""Reference data: cities and venues with their seat layout. Idempotent; runs after the migrations.

Events are not seeded: managers create and publish them (POST/PATCH /v1/manager/events), so that every
event reaches queue and reservation through event.published.
"""
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from . import layouts
from .models import City, Venue, Zone

NAMESPACE = uuid.UUID("11111111-1111-1111-1111-111111111111")

CITIES = [("CDMX", "Mexico City"), ("MTY", "Monterrey"), ("GDL", "Guadalajara")]
# (city, name, shape): one venue of each size per city.
VENUES = [
    ("CDMX", "Mexico City Stadium", "grand_stadium"),
    ("CDMX", "Mexico City Arena", "stadium"),
    ("CDMX", "National Auditorium", "auditorium"),
    ("CDMX", "Metropolitan Theater", "theater"),
    ("MTY", "Monterrey Stadium", "grand_stadium"),
    ("MTY", "Monterrey Arena", "stadium"),
    ("MTY", "Citibanamex Auditorium", "auditorium"),
    ("MTY", "Monterrey Stage", "theater"),
    ("GDL", "Guadalajara Stadium", "grand_stadium"),
    ("GDL", "Guadalajara Arena", "stadium"),
    ("GDL", "Telmex Auditorium", "auditorium"),
    ("GDL", "Diana Theater", "theater"),
]


def venue_id(city_id: str, name: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{city_id}:{name}")


def seed(session: Session) -> int:
    """Returns the number of venues created. Those that exist only get the current names of their zones."""
    for city_id, name in CITIES:
        if session.get(City, city_id) is None:
            session.add(City(id=city_id, name=name))
    session.flush()
    existing = set(session.scalars(select(Venue.id)))
    created = 0
    for city_id, name, shape in VENUES:
        vid = venue_id(city_id, name)
        zones, plan = layouts.build(shape)
        if vid in existing:  # the names people read may change between versions; ids and seats do not
            names = {z["zone_id"]: z["name"] for z in zones}
            for zone in session.scalars(select(Zone).where(Zone.venue_id == vid)):
                zone.name = names.get(zone.zone_id, zone.name)
            continue
        counts = [sum(len(r["seats"]) for r in z["rows"]) for z in zones]
        session.add(Venue(id=vid, city_id=city_id, name=name, venue_class=layouts.SHAPE_CLASS[shape],
                          shape=shape, capacity=sum(counts), plan=plan))
        session.flush()
        session.add_all(Zone(venue_id=vid, zone_id=z["zone_id"], name=z["name"], position=i,
                             seat_count=count, default_price_minor=z["default_price_minor"],
                             layout=z["rows"])
                        for i, (z, count) in enumerate(zip(zones, counts)))
        created += 1
    return created


def run(url: str) -> int:
    engine = create_engine(url)
    try:
        with Session(engine) as session, session.begin():
            return seed(session)
    finally:
        engine.dispose()
