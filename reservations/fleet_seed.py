"""Sample government fleet (20 vehicles) so every database has vehicles to book.

Used by migration 0003 (runs once on every database: local, groupmates', CI)
and by `manage.py seed_vehicles` (re-adds any that were removed). Plate
numbers are made up for this project.

Adding is idempotent: vehicles are matched by plate number, and existing
ones are never changed or deleted.
"""

SAMPLE_FLEET = [
    # plate,       make/model,                       type,     seats
    ("SGA 1001", "Toyota Hiace Commuter", "Van", 15),
    ("SGA 1002", "Toyota Hiace Commuter", "Van", 15),
    ("SGA 1003", "Toyota Hiace Commuter", "Van", 15),
    ("SGA 1004", "Toyota Hiace Commuter", "Van", 15),
    ("SGA 1005", "Toyota Innova", "MPV", 7),
    ("SGA 1006", "Toyota Innova", "MPV", 7),
    ("SGA 1007", "Toyota Innova", "MPV", 7),
    ("SGA 1008", "Mitsubishi Montero Sport", "SUV", 7),
    ("SGA 1009", "Mitsubishi Montero Sport", "SUV", 7),
    ("SGA 1010", "Toyota Fortuner", "SUV", 7),
    ("SGA 1011", "Toyota Fortuner", "SUV", 7),
    ("SGA 1012", "Toyota Hilux", "Pickup", 5),
    ("SGA 1013", "Toyota Hilux", "Pickup", 5),
    ("SGA 1014", "Nissan Navara", "Pickup", 5),
    ("SGA 1015", "Isuzu D-Max", "Pickup", 5),
    ("SGA 1016", "Toyota Vios", "Sedan", 5),
    ("SGA 1017", "Toyota Vios", "Sedan", 5),
    ("SGA 1018", "Mitsubishi L300", "Van", 12),
    ("SGA 1019", "Hyundai Staria", "Van", 11),
    ("SGA 1020", "Toyota Coaster", "Bus", 29),
]


def seed_sample_fleet(vehicle_model):
    """Add any missing sample vehicles. Returns how many were created.

    `vehicle_model` is passed in so the migration can use its historical model.
    """
    created = 0
    for plate, name, vehicle_type, capacity in SAMPLE_FLEET:
        _, was_created = vehicle_model.objects.get_or_create(
            plate_number=plate,
            defaults={"name": name, "vehicle_type": vehicle_type, "capacity": capacity, "is_active": True},
        )
        created += was_created
    return created
