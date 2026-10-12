import copy

from aiops_its.its.inventory import document as module
from tests.unit.its.catalog_doc import document


def test_seed_upgrade_preserves_edits_and_existing_assets():
    merge = getattr(module, 'merge_iot_seed', None)
    assert callable(merge), 'inventory needs an additive upgrade rather than a reset'
    old = document()
    new = copy.deepcopy(old)
    new['device_types']['camera']['label_vi'] = 'Camera an ninh/giám sát'
    new['device_types']['vms']['label_vi'] = 'VMS cập nhật'
    new['device_types']['water_level'] = copy.deepcopy(new['device_types']['vms'])
    new['devices']['WATER-1'] = {'type': 'water_level'}
    new['sites']['s1']['cabinets']['CB-1']['switches']['SW-1-IOT'] = {'uplink': 'UP-1', 'ports': {1: 'WATER-1'}}
    current = copy.deepcopy(old)
    current['device_types']['vms']['metrics'][0]['critical'] = 22
    current['devices']['CAM-1']['display_name'] = 'Camera đã đặt tên'
    before = copy.deepcopy(current)
    upgraded = merge(current, old, new)
    assert upgraded['devices']['CAM-1']['display_name'] == 'Camera đã đặt tên'
    assert upgraded['device_types']['vms']['metrics'][0]['critical'] == 22
    assert upgraded['device_types']['camera']['label_vi'] == 'Camera an ninh/giám sát'
    assert upgraded['devices']['WATER-1']['type'] == 'water_level'
    assert current == before
    assert merge(upgraded, old, new) == upgraded


def test_seed_upgrade_skips_real_sites():
    merge = getattr(module, 'merge_iot_seed', None)
    assert callable(merge)
    old = document()
    new = copy.deepcopy(old)
    new['devices']['WATER-1'] = {'type': 'vms'}
    new['sites']['s1']['cabinets']['CB-1']['switches']['SW-1-IOT'] = {'uplink': 'UP-1', 'ports': {1: 'WATER-1'}}
    current = copy.deepcopy(old)
    current['sites']['s1']['telemetry_source'] = 'real'
    upgraded = merge(current, old, new)
    assert 'WATER-1' not in upgraded['devices']
