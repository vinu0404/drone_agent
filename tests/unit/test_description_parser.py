from ingest.description_parser import parse_description


def test_parse_vehicle_with_make_model_color():
    objs = parse_description("Blue Ford F150 pickup truck at main gate")
    assert len(objs) == 1
    o = objs[0]
    assert (o.object_class, o.label) == ("vehicle", "pickup truck")
    assert o.attributes == {"color": "blue", "make": "Ford", "model": "F150"}


def test_parse_make_without_noun_implies_vehicle():
    objs = parse_description("Blue Ford F150 spotted at garage")
    assert len(objs) == 1
    assert objs[0].label == "pickup truck"
    assert objs[0].attributes["make"] == "Ford" and objs[0].attributes["color"] == "blue"


def test_parse_person_clothing_and_activity():
    objs = parse_description("Person in a black hoodie standing at the main gate")
    assert len(objs) == 1
    assert objs[0].object_class == "person"
    assert objs[0].attributes["clothing"] == "black hoodie"
    assert objs[0].attributes["activity"] == "standing"


def test_parse_counts_people():
    assert len(parse_description("Two people loitering near the fence")) == 2
    assert len(parse_description("People near the fence")) == 2
    assert len(parse_description("A man walking")) == 1


def test_parse_multiple_objects_keep_their_own_attributes():
    objs = parse_description("Red car parked next to a white van")
    labels = {(o.label, o.attributes.get("color")) for o in objs}
    assert labels == {("car", "red"), ("van", "white")}


def test_parse_empty_scene():
    assert parse_description("Drone docked, no activity") == []
    assert parse_description("Parking lot empty") == []


def test_car_park_is_a_place_not_a_car():
    objs = parse_description("Grey truck driving through the car park")
    assert [o.label for o in objs] == ["truck"]


def test_make_far_from_noun_does_not_leak():
    objs = parse_description("Ford F150 parked near the red car")
    by_label = {o.label: o.attributes for o in objs}
    assert by_label["pickup truck"]["make"] == "Ford"
    assert "make" not in by_label["car"]


def test_named_models_without_digits_and_plural_garments():
    hilux = parse_description("Red Toyota Hilux spotted at the garage")[0]
    assert hilux.label == "pickup truck"
    assert (hilux.attributes["color"], hilux.attributes["make"], hilux.attributes["model"]) == ("red", "Toyota", "Hilux")
    workers = parse_description("Two workers in orange vests unloading boxes")
    assert len(workers) == 2 and workers[0].attributes["clothing"] == "orange vests"


def test_negated_objects_are_ignored():
    assert parse_description("Fence line clear, no people") == []
