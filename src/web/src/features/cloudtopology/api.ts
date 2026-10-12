import type {CloudScope,ScopeOption,CloudSnapshotResponse,CloudWindow} from './types';

export class CloudApiError extends Error { constructor(public status:number){super(status===404?'Không tìm thấy ứng dụng hoặc dịch vụ.':status===422?'Scope hoặc bộ lọc không hợp lệ.':'Không tải được topology. Hãy thử lại.');} }
async function request<T>(url:string,signal?:AbortSignal):Promise<T>{const response=await fetch(url,{signal});if(!response.ok)throw new CloudApiError(response.status);return response.json();}
export async function fetchCloudScopes({signal}:{signal?:AbortSignal}={}):Promise<ScopeOption[]>{return (await request<{items:ScopeOption[]}>('/api/v1/topology/cloud/scopes',signal)).items;}
export function fetchCloudTopology(scope:CloudScope,window:CloudWindow,focusService?:string,depth=1,signal?:AbortSignal):Promise<CloudSnapshotResponse>{
  const params=new URLSearchParams({application_id:scope.application_id,environment:scope.environment,namespace:scope.namespace,window,depth:String(depth)});
  if(focusService)params.set('service',focusService);
  return request('/api/v1/topology/cloud?'+params,signal);
}
