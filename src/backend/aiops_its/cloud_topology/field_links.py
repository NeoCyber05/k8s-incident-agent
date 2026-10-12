from .models import CloudKey,FieldReference


def resolve_field_links(scope,catalog,its_topology):
    nodes=its_topology if isinstance(its_topology,dict) else its_topology.nodes
    result={}
    for link in catalog.topology.get('field_links',[]):
        if (link['application_id'],link['environment'],link['namespace'])!=(scope.application_id,scope.environment,scope.namespace): continue
        if link['node_id'] not in nodes: raise ValueError('unknown ITS node in explicit field mapping')
        if link['service'] not in {n.key.service_name for n in catalog.nodes(scope)}: raise ValueError('unknown cloud service in field mapping')
        key=CloudKey(scope,link['service'])
        result.setdefault(key,[]).append(FieldReference(link['node_id'],link['relation'],link['evidence_ref']))
    return {key:tuple(refs) for key,refs in result.items()}
