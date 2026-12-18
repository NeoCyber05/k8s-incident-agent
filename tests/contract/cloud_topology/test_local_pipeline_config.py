from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parents[3]


def test_single_generator_with_bounded_identity_dimensions():
    config=yaml.safe_load((ROOT/'infra/local/tempo/tempo.yml').read_text())
    generator=config['metrics_generator']
    assert generator['processor']['service_graphs']['dimensions']==['cloud.application','deployment.environment','service.namespace']
    assert generator['storage']['remote_write'][0]['url']=='http://prometheus:9090/api/v1/write'
    assert config['overrides']['defaults']['metrics_generator']['processors']==['service-graphs','span-metrics']
    compose=yaml.safe_load((ROOT/'infra/local/compose.yaml').read_text())
    assert '--web.enable-remote-write-receiver' in compose['services']['prometheus']['command']
    assert 'OTEL_EXPORTER_OTLP_ENDPOINT=http://alloy:4318' in compose['services']['k8s-incident-agent-api']['environment']
