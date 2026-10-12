"""Deterministic demo expansion at seed boundaries; never used on stored reads."""
from __future__ import annotations

import copy
from collections import Counter

from aiops_its.its.catalog import TopologyConfigurationError

CITY_QUOTAS = dict(camera=2000, traffic_camera=2500, anpr_camera=500,
                   controller=500, vms=300, temperature_humidity=150,
                   water_level=150, water_flow=100, wind_sensor=100,
                   rain_gauge=100, visibility_sensor=100, air_quality=100,
                   light_sensor=100, sensor=150, speed_radar=100, weather_station=50)
CAMERA_TYPES = frozenset(('camera', 'traffic_camera', 'anpr_camera'))


def expand_fleet(document: dict, profile: str | None = None) -> dict:
    """Consume a fleet directive or explicit profile without changing the input.

    A materialized document has no directive, so repeated calls are inert.
    Explicit expansion validates all global IDs before returning a new seed.
    """
    result = copy.deepcopy(document)
    directive = result.pop('fleet', None)
    if directive is not None and not isinstance(directive, dict):
        raise TopologyConfigurationError('fleet must be a mapping')
    selected = profile if profile is not None else (directive or {}).get('profile')
    if selected is None:
        return result
    if selected not in ('small', 'city', 'stress'):
        raise TopologyConfigurationError(f'unknown fleet profile {selected!r}')
    if selected == 'small':
        return result
    multiplier = 2 if selected == 'stress' else 1
    counts = Counter(d['type'] for d in result['devices'].values())
    if any(k not in CITY_QUOTAS or v > CITY_QUOTAS[k]*multiplier for k,v in counts.items()):
        raise TopologyConfigurationError('compact seed exceeds fleet quotas')
    additions = [(kind, n) for kind, quota in CITY_QUOTAS.items()
                 for n in range(counts[kind]+1, quota*multiplier+1)]
    from aiops_its.its.topology import parse_topology
    if not additions:
        parse_topology(result)
        return result
    # Stress is an append-only extension of City, including port attachments
    # and device coordinates. Explicit upgrades can therefore migrate whole
    # new sites without colliding with already persisted City devices.
    if selected == 'stress':
        result = expand_fleet(result, 'city')
        counts = Counter(d['type'] for d in result['devices'].values())
        additions = [(kind, n) for kind, quota in CITY_QUOTAS.items()
                     for n in range(counts[kind]+1, quota*2+1)]
    used = {n.id for n in parse_topology(result).nodes()}
    site_count = 500 if selected == 'stress' else 494
    site_offset = 494 if selected == 'stress' else 0
    generated = []
    for index in range(site_offset, site_offset+site_count):
        suffix = f'{index+1:04d}'
        site_id, up_id, cb_id, sw_id = (f'SIM-{kind}-{suffix}' for kind in ('SITE','UP','CB','SW'))
        geo = {'lat': round(20.94 + ((index*0.61803398875) % 1)*0.155,6),
               'lon': round(105.72 + ((index*0.41421356237) % 1)*0.19,6)}
        site = {'display_name': f'Điểm ITS mô phỏng {suffix}', 'telemetry_source':'simulator',
                'route':'Synthetic Hanoi demo inventory', 'geo':geo,
                'uplinks':{up_id:{'provider':'simulator'}},
                'cabinets':{cb_id:{'geo':geo, 'power_feed':'simulated',
                            'switches':{sw_id:{'uplink':up_id,'ports':{}}}}}}
        ids = {site_id,up_id,cb_id,sw_id}
        if used & ids:
            raise TopologyConfigurationError('generated fleet global ID collision')
        used.update(ids)
        result['sites'][site_id] = site
        generated.append((site,site['cabinets'][cb_id]['switches'][sw_id]['ports']))
    for index,(kind,number) in enumerate(additions):
        device_id = f'SIM-{kind.upper()}-{number:05d}'
        if device_id in used:
            raise TopologyConfigurationError(f'generated fleet ID collision {device_id}')
        used.add(device_id)
        site,ports = generated[index % site_count]
        slot = len(ports)+1
        ports[str(slot)] = device_id
        poe = float(result['device_types'][kind].get('poe_watts',0)) > 0
        result['devices'][device_id] = {
            'type':kind,'display_name':f'Simulated {kind} {number}',
            'model':'Simulated city demo device',
            'geo':{'lat':round(site['geo']['lat']+slot*0.000015,6),
                   'lon':round(site['geo']['lon']+slot*0.000012,6)},
            'power_source':'poe' if poe else 'local_dc',
            'transport':'ethernet' if poe else 'field_gateway',
            **({'cross_section_area_m2':2.5} if kind=='water_flow' else {})}
    parse_topology(result)
    return result


def fleet_metadata(topology, profile: str | None = None) -> dict:
    counts = Counter(n.device_type for n in topology.devices())
    size = sum(counts.values())
    return {'profile':profile or {94:'small',7000:'city',14000:'stress'}.get(size,'custom'),
            'devices':size,'cameras':sum(counts[k] for k in CAMERA_TYPES),
            'other_devices':sum(v for k,v in counts.items() if k not in CAMERA_TYPES),
            'sites':len(topology.nodes('site')),'device_types':dict(counts),
            'simulated_sites':len(topology.sites_by_source('simulator'))}
