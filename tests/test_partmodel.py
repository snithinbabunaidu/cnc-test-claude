"""The part model must carry everything the manifest says, and convert units exactly."""
from pathlib import Path

import pytest

from swissnc.partmodel import PartModel
from swissnc.schemas import Dim, Feature, FeatureKind, RequirementsManifest
from swissnc.verify import verify_program

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load(name):
    return RequirementsManifest.model_validate_json((EXAMPLES / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["simple_step_manifest.json", "o3201_manifest.json"])
def test_manifest_round_trip_keeps_profile_and_features(name):
    manifest = load(name)
    back = PartModel.from_manifest(manifest).to_manifest()
    assert back.turned_profile() == manifest.turned_profile()
    assert {f.id: f for f in back.features} == {f.id: f for f in manifest.features}
    assert back.model_dump(exclude={"features"}) == manifest.model_dump(exclude={"features"})


def test_round_tripped_manifest_gives_the_same_verdict(verified_machine):
    manifest = load("simple_step_manifest.json")
    nc = (Path(__file__).parent / "fixtures" / "simple_step_base.nc").read_text(encoding="utf-8")
    report = verify_program(nc, PartModel.from_manifest(manifest).to_manifest(), assume_start_at_reference=True,
                            machine_override=verified_machine)
    assert report.verdict == "GO", report.verdict_reasons


def test_inches_are_converted_once_even_when_a_value_is_shared():
    diameter = Dim(value=25.4, plus=0.254, unit="mm")
    manifest = RequirementsManifest(unit="mm", stock_diameter=Dim(value=50.8, unit="mm"), features=[
        Feature(id="F1", kind=FeatureKind.od_cylinder, diameter=diameter,
                z_start=Dim(value=0, unit="mm"), z_end=Dim(value=12.7, unit="mm"))])
    part = PartModel.from_manifest(manifest)
    inches = part.in_inches()
    segment = inches.segments[0]
    assert (segment.d_start.value, segment.d_end.value, segment.z_end.value) == (1.0, 1.0, 0.5)
    assert segment.d_start.plus == pytest.approx(0.01)
    assert inches.stock_diameter.value == 2.0 and inches.units == "in"
    assert part.segments[0].d_start.value == 25.4  # the original is untouched


def test_building_a_part_model_does_not_change_the_manifest():
    manifest = load("simple_step_manifest.json")
    part = PartModel.from_manifest(manifest)
    part.segments[0].d_start.value = 9.0
    assert manifest.features[1].diameter.value != 9.0
