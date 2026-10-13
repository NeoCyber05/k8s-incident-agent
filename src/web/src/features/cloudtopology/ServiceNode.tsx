import {memo} from 'react';
import {Handle,Position} from '@xyflow/react';
import type {NodeProps} from '@xyflow/react';
import {Database,Network,Server,Cpu,Radio,Layers} from 'lucide-react';
import {formatMetric,healthLabel,heatLevel,metricLabel} from './model';
import type {ServiceFlowNode} from './model';

export const ServiceNode=memo(function ServiceNode({data,selected}:NodeProps<ServiceFlowNode>){
  const n=data.node;
  const Icon=n.kind==='database'?Database:n.kind==='worker'?Cpu:n.kind==='collector'||n.kind==='field_gateway'?Radio:n.kind==='reverse_proxy'?Network:n.kind==='telemetry'?Layers:Server;
  const keys=n.kind==='worker'?['job_throughput','queue_latency','availability']:['requests','error_ratio','latency_p95'];
  const incidents=n.incidents.length;
  return (
    <div className="cloud-node" data-health={n.health} data-kind={n.kind} data-pulse={data.pulse} data-selected={selected} data-dimmed={data.dimmed} data-impact={data.impact}>
      <Handle type="target" position={Position.Left}/>
      <Handle type="source" position={Position.Right}/>
      <div className="cloud-node-head">
        <span className="cloud-node-icon"><Icon size={15}/></span>
        <div className="cloud-node-info">
          <strong title={n.display_name}>{n.display_name}</strong>
          <small>{n.kind}{incidents?` · ${incidents} sự cố`:''}</small>
        </div>
        <span className="cloud-node-dot" role="img" aria-label={healthLabel[n.health]} title={healthLabel[n.health]}/>
      </div>
      <div className="cloud-node-metrics">
        {keys.map(k=>(
          <div key={k} data-level={heatLevel(k,n.metrics[k])}>
            <small>{metricLabel[k]}</small>
            <b title={formatMetric(n.metrics[k])}>{formatMetric(n.metrics[k])}</b>
          </div>
        ))}
      </div>
      {data.impact&&<span className="cloud-impact-tag">{data.impact==='observed'?'Có thể bị ảnh hưởng':'Phụ thuộc khai báo'}</span>}
    </div>
  );
});
