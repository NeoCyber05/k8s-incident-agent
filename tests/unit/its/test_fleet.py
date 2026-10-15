import copy
from collections import Counter

import pytest
import yaml

from aiops_its.its.fleet import CITY_QUOTAS, expand_fleet
from aiops_its.its.inventory.document import merge_iot_seed, normalize
from aiops_its.its.inventory.service import seed_document
from aiops_its.its.topology import default_topology_path, load_topology, parse_topology, TopologyConfigurationError


def compact():
    return yaml.safe_load(default_topology_path().read_text(encoding='utf-8'))


@pytest.mark.parametrize('profile,size,sites,multiplier', [('small',94,6,0), ('city',7000,500,1), ('stress',14000,1000,2)])
def test_profiles_preserve_original_and_validate(profile,size,sites,multiplier):
    original = compact()
    result = expand_fleet(original, profile)
    assert len(result['devices']) == size
    assert len(result['sites']) == sites
    assert 'fleet' not in result
    assert all(result['sites'][key] == value for key,value in original['sites'].items())
    assert all(result['devices'][key] == value for key,value in original['devices'].items())
    topology = parse_topology(result)
    assert all(n.geo for n in topology.devices())
    if multiplier:
        assert Counter(n.device_type for n in topology.devices()) == {k:v*multiplier for k,v in CITY_QUOTAS.items()}
    assert expand_fleet(result) == result
    assert expand_fleet(result, profile) == result
    assert expand_fleet(original, profile) == result
    small = parse_topology(expand_fleet(original,'small'))
    for node in small.nodes():
        assert topology.blast_radius(node.id) == small.blast_radius(node.id)


def test_default_seed_and_yaml_share_city():
    assert len(load_topology(default_topology_path()).devices()) == 7000
    assert seed_document() == normalize(expand_fleet(compact()))
    assert len(load_topology(default_topology_path(),profile='small').devices()) == 94
    with pytest.raises(TopologyConfigurationError):
        expand_fleet(compact(),'bogus')


def test_whole_site_upgrade_is_safe_and_idempotent():
    old = expand_fleet(compact(),'small')
    city = expand_fleet(compact(),'city')
    migrated = merge_iot_seed(old,old,city)
    assert len(migrated['devices']) == 7000
    assert merge_iot_seed(migrated,old,city) == migrated
    first = next(k for k in city['sites'] if k not in old['sites'])
    collision = copy.deepcopy(old)
    collision['sites'][first] = {'telemetry_source':'real','uplinks':{},'cabinets':{}}
    protected = merge_iot_seed(collision,old,city)
    assert protected['sites'][first] == collision['sites'][first]
    assert len(protected['devices']) < 7000
    # A cross-kind global ID collision must skip the entire new site.
    collision = copy.deepcopy(old)
    uplink = next(iter(city['sites'][first]['uplinks']))
    collision['sites'][uplink] = {'telemetry_source':'real','uplinks':{},'cabinets':{}}
    assert first not in merge_iot_seed(collision,old,city)['sites']
    collision = copy.deepcopy(old)
    generated_device = next(device for cabinet in city['sites'][first]['cabinets'].values()
                            for switch in cabinet['switches'].values() for device in switch['ports'].values())
    original_device = next(iter(collision['devices']))
    collision['devices'][generated_device] = collision['devices'].pop(original_device)
    for site in collision['sites'].values():
        for cabinet in site.get('cabinets',{}).values():
            for switch in cabinet.get('switches',{}).values():
                for port,device in switch['ports'].items():
                    if device == original_device:
                        switch['ports'][port] = generated_device
    protected = merge_iot_seed(collision,old,city)
    assert first not in protected['sites']
    assert protected['devices'][generated_device] == collision['devices'][generated_device]


def test_deleted_persisted_device_is_not_regenerated():
    city = expand_fleet(compact(),'city')
    device = next(k for k in city['devices'] if k not in compact()['devices'])
    from aiops_its.its.inventory.document import delete_item
    edited = delete_item(city,'devices',device)
    assert device not in parse_topology(edited)
    assert device not in merge_iot_seed(edited,expand_fleet(compact(),'small'),city)['devices']


def test_city_rejects_competing_roots_without_independent_switch_branches():
    from aiops_its.benchmarks.its.catalog import BenchmarkConfigError, load_benchmark_config, select_cases

    # City inventory intentionally has one switch per generated site. Never
    # replace the independent competing fault by its own upstream outage.
    with pytest.raises(BenchmarkConfigError, match='separate switch branches'):
        select_cases(load_benchmark_config(), load_topology(default_topology_path()), 'iot')


def test_independent_branch_fixture_generates_300_distinct_legacy_cases():
    from aiops_its.benchmarks.its.catalog import load_benchmark_config, select_cases
    from aiops_its.benchmarks.its.iot import intervention_fingerprint
    from aiops_its.benchmarks.its.iot2 import iot2_topology
    topology = iot2_topology()
    selection = select_cases(load_benchmark_config(), topology, 'iot')
    assert len({intervention_fingerprint(case) for case in selection.cases}) == 300
    assert selection.repeats == 1
    assert Counter(case.difficulty for case in selection.cases) == {'easy':60,'medium':90,'hard':150}
    again = select_cases(load_benchmark_config(), topology, 'iot')
    assert selection.cases == again.cases
    same_site = [case for case in selection.cases
                 if '/upstream_plus_independent_sensor/' in case.case_id and len({root.site for root in case.roots}) == 1]
    assert len(same_site) == 15
    assert all(case.roots[0].node not in topology.ancestors(case.roots[1].node) for case in same_site)


@pytest.mark.asyncio
async def test_persisted_document_read_never_expands():
    from aiops_its.its.inventory.service import InventoryService
    class Collection:
        async def find_one(self, query):
            # Even a legacy directive on a saved document cannot regenerate assets.
            return {'revision':12, 'document':compact()}
    class Database:
        def __getitem__(self, key):
            return Collection()
    revision, saved = await InventoryService(Database()).document()
    assert revision == 12
    assert len(saved['devices']) == 94


def test_city_to_stress_upgrade_preserves_city_prefix_and_edits():
    small = expand_fleet(compact(), 'small')
    city = expand_fleet(compact(), 'city')
    stress = expand_fleet(compact(), 'stress')
    migrated_city = merge_iot_seed(small, small, city)
    upgraded = merge_iot_seed(migrated_city, city, stress)
    assert len(upgraded['devices']) == 14000
    assert upgraded == stress
    assert expand_fleet(city, 'stress') == stress
    assert all(stress['sites'][key] == value for key, value in city['sites'].items())
    assert all(stress['devices'][key] == value for key, value in city['devices'].items())
    assert merge_iot_seed(upgraded, city, stress) == upgraded
    from aiops_its.its.inventory.document import delete_item
    removed = next(key for key in city['devices'] if key not in small['devices'])
    edited = delete_item(city, 'devices', removed)
    edited['devices']['CAM-01']['display_name'] = 'User camera name'
    protected = merge_iot_seed(edited, city, stress)
    assert len(protected['devices']) == 13999
    assert removed not in protected['devices']
    assert protected['devices']['CAM-01']['display_name'] == 'User camera name'
    assert merge_iot_seed(protected, city, stress) == protected
    parse_topology(protected)
