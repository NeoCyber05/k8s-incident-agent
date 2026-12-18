import { expect,it,vi,beforeEach } from 'vitest';
import { act,fireEvent,render,screen,within,waitFor } from '@testing-library/react';
import { QueryClient,QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter,useNavigate } from 'react-router-dom';
import { CloudTopologyPage } from './CloudTopologyPage';
import { fetchCloudScopes,fetchCloudTopology } from './api';
import { cloudFixture,scopeFixture } from './fixtures';
vi.mock('./api',()=>({fetchCloudScopes:vi.fn(),fetchCloudTopology:vi.fn()}));
vi.mock('./ServiceTopologyMap',()=>({ServiceTopologyMap:({snapshot,onSelectNode,onSelectEdge,onClear,visibleIds}:any)=> <div data-testid="graph">{snapshot.scope.application_id}{snapshot.nodes.filter((n:any)=>visibleIds.has(n.id)).map((n:any)=><button key={n.id} onClick={()=>onSelectNode(n.id)}>{'Chọn '+n.display_name}</button>)}<button onClick={()=>onSelectEdge(snapshot.edges[0].id)}>Chọn liên kết</button><button onClick={onClear}>Bỏ chọn graph</button></div>}));
beforeEach(()=>{vi.clearAllMocks();vi.mocked(fetchCloudScopes).mockResolvedValue([scopeFixture,{...scopeFixture,application_id:'other',display_name:'Other',namespace:'ns'}]);vi.mocked(fetchCloudTopology).mockResolvedValue(cloudFixture);});
const renderPage=(url='/cloud-topology')=>render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><MemoryRouter initialEntries={[url]}><CloudTopologyPage/></MemoryRouter></QueryClientProvider>);
it('filters by health segment and shows the heatmap matrix',async()=>{
  renderPage();
  await screen.findByTestId('graph');
  fireEvent.click(screen.getByRole('button',{name:'Heatmap'}));
  const matrix=screen.getByRole('table',{name:'Ma trận sức khỏe dịch vụ'});
  expect(within(matrix).getByRole('button',{name:'k8s-incident-agent-api'})).toBeVisible();
  fireEvent.click(within(screen.getByRole('group',{name:'Lọc trạng thái dịch vụ'})).getByRole('button',{name:/Chưa rõ/}));
  expect(within(matrix).queryByRole('button',{name:'k8s-incident-agent-api'})).toBeNull();
  fireEvent.click(within(matrix).getByRole('button',{name:'postgres'}));
  expect(screen.getAllByRole('complementary',{name:'Chi tiết topology'})).toHaveLength(1);
});
it('clears search before dismissing the shared drawer with Escape from the page',async()=>{
  renderPage('/cloud-topology?window=15m&depth=3');
  await screen.findByTestId('graph');
  const trigger=screen.getByRole('button',{name:'Chọn sample-service'});
  trigger.focus();fireEvent.click(trigger);
  expect(screen.getAllByRole('complementary')).toHaveLength(1);
  await waitFor(()=>expect(fetchCloudTopology).toHaveBeenCalledWith(scopeFixture,'15m','sample-service',3,expect.any(AbortSignal)));
  fireEvent.keyDown(screen.getByRole('combobox',{name:'Độ sâu ảnh hưởng'}),{key:'Escape'});
  expect(screen.getByRole('complementary')).toBeVisible();
  const search=screen.getByRole('textbox',{name:'Tìm dịch vụ'});
  fireEvent.keyDown(document.body,{key:'/'});
  expect(search).toHaveFocus();
  fireEvent.change(search,{target:{value:'sample'}});
  fireEvent.keyDown(search,{key:'Escape'});
  expect(search).toHaveValue('');
  expect(screen.getByRole('complementary')).toBeVisible();
  fireEvent.keyDown(search,{key:'Escape'});
  expect(screen.queryByRole('complementary')).toBeNull();
  expect(trigger).toHaveFocus();
});
it('resets transient filters when a scope changes through navigation',async()=>{
  function Navigation(){const navigate=useNavigate();return <button onClick={()=>navigate('/cloud-topology?application_id=other')}>Đi scope khác</button>;}
  vi.mocked(fetchCloudTopology).mockImplementation(s=>Promise.resolve({...cloudFixture,scope:s}));
  render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><MemoryRouter><Navigation/><CloudTopologyPage/></MemoryRouter></QueryClientProvider>);
  await screen.findByTestId('graph');
  fireEvent.click(screen.getByRole('button',{name:'Heatmap'}));
  fireEvent.change(screen.getByRole('textbox',{name:'Tìm dịch vụ'}),{target:{value:'postgres'}});
  fireEvent.click(screen.getByRole('button',{name:/Chưa rõ 1/}));
  fireEvent.click(screen.getByRole('button',{name:'Đi scope khác'}));
  await waitFor(()=>expect(fetchCloudTopology).toHaveBeenCalledWith(expect.objectContaining({application_id:'other'}),'5m',undefined,1,expect.any(AbortSignal)));
  expect(await screen.findByRole('textbox',{name:'Tìm dịch vụ'})).toHaveValue('');
  expect(screen.getByRole('button',{name:/Tất cả 3/})).toHaveAttribute('aria-pressed','true');
});
it('returns focus to a row action after opening details by clicking the row',async()=>{
  renderPage();await screen.findByTestId('graph');
  fireEvent.click(screen.getByRole('button',{name:'Danh mục'}));
  const action=screen.getByRole('button',{name:'Xem chi tiết postgres'});
  fireEvent.click(action.closest('tr')!);
  fireEvent.keyDown(screen.getByRole('complementary'),{key:'Escape'});
  expect(action).toHaveFocus();
});
it('keeps the chosen edge details when there is already a selected service',async()=>{
  renderPage('/cloud-topology?service=sample-service');await screen.findByTestId('graph');
  fireEvent.click(screen.getByRole('button',{name:'Chọn liên kết'}));
  const details=screen.getByRole('complementary');
  expect(within(details).getByText('Liên kết')).toBeVisible();
  expect(within(details).getByText('tempo:servicegraph')).toBeVisible();
  expect(within(details).queryByRole('tablist')).toBeNull();
});
it('shows missing ingress as an em dash and an observed zero as zero',async()=>{
  const gateway={...cloudFixture.nodes[0],kind:'reverse_proxy',metrics:{}};
  vi.mocked(fetchCloudTopology).mockResolvedValue({...cloudFixture,nodes:[gateway]});
  const {unmount}=renderPage();await screen.findByTestId('graph');
  expect(screen.getByText('RPS tại ingress').closest('.ui-kpi')?.querySelector('.ui-kpi-value')).toHaveTextContent('—');
  unmount();
  vi.mocked(fetchCloudTopology).mockResolvedValue({...cloudFixture,nodes:[{...gateway,metrics:{requests:{value:0,unit:'req/s',quality:'full',source:'prometheus',observed_at:cloudFixture.generated_at}}}]});
  renderPage();await screen.findByTestId('graph');
  expect(screen.getByText('RPS tại ingress').closest('.ui-kpi')?.querySelector('.ui-kpi-value')).toHaveTextContent('0 req/s');
});
it('includes disconnected services in the critical segment and its count',async()=>{
  vi.mocked(fetchCloudTopology).mockResolvedValue({...cloudFixture,nodes:[{...cloudFixture.nodes[0],health:'critical'},{...cloudFixture.nodes[1],health:'offline'},cloudFixture.nodes[2]]});
  renderPage();await screen.findByTestId('graph');
  fireEvent.click(screen.getByRole('button',{name:'Nghiêm trọng 2'}));
  fireEvent.click(screen.getByRole('button',{name:'Heatmap'}));
  const matrix=screen.getByRole('table',{name:'Ma trận sức khỏe dịch vụ'});
  expect(within(matrix).getByRole('button',{name:'k8s-incident-agent-api'})).toBeVisible();
  expect(within(matrix).getByRole('button',{name:'sample-service'})).toBeVisible();
  expect(within(matrix).queryByRole('button',{name:'postgres'})).toBeNull();
});
it('draws KPI trends from distinct fetched snapshots and clears them for another scope',async()=>{
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}});
  render(<QueryClientProvider client={client}><MemoryRouter><CloudTopologyPage/></MemoryRouter></QueryClientProvider>);
  await screen.findByTestId('graph');
  const label='Số dịch vụ hoạt động qua các lần làm mới gần đây';
  expect(screen.queryByRole('img',{name:label})).toBeNull();
  vi.mocked(fetchCloudTopology).mockResolvedValue({...cloudFixture,generated_at:'2026-10-08T07:00:15Z',nodes:cloudFixture.nodes.map(n=>n.service_name==='sample-service'?{...n,health:'degraded'}:n)});
  await act(async()=>{await client.invalidateQueries({queryKey:['cloud-topology']});});
  expect(await screen.findByRole('img',{name:label})).toBeVisible();
  vi.mocked(fetchCloudTopology).mockImplementation(s=>Promise.resolve({...cloudFixture,scope:s}));
  fireEvent.change(screen.getByRole('combobox',{name:'Ứng dụng'}),{target:{value:'other'}});
  await waitFor(()=>expect(screen.getByTestId('graph')).toHaveTextContent('other'));
  expect(screen.queryByRole('img',{name:label})).toBeNull();
});
it('offers scopes and explains partial sources',async()=>{
  renderPage();
  expect(await screen.findByRole('combobox',{name:'Ứng dụng'})).toBeVisible();
  expect(await screen.findByTestId('graph')).toHaveTextContent('k8s-incident-agent-local');
  expect(screen.getByText(/Đang hiển thị bằng chứng cũ/)).toBeVisible();
});
it('does not display an old scope while its new request is pending',async()=>{
  let resolveOld:any; const pending=new Promise<any>(r=>resolveOld=r);
  vi.mocked(fetchCloudTopology).mockImplementation((s)=>s.application_id==='other'?Promise.resolve({...cloudFixture,scope:s}):pending);
  renderPage();
  await screen.findByRole('option',{name:'Other'});
  fireEvent.change(await screen.findByRole('combobox',{name:'Ứng dụng'}),{target:{value:'other'}});
  expect(await screen.findByTestId('graph')).toHaveTextContent('other');
  resolveOld(cloudFixture);
  expect(screen.getByTestId('graph')).toHaveTextContent('other');
});
it('shows invalid scope links without silently changing application',async()=>{
  renderPage('/cloud-topology?application_id=missing');
  expect(await screen.findByText('Không tìm thấy scope trong liên kết.')).toBeVisible();
});
it('switches to a sortable table with keyboard-accessible details and filters',async()=>{
  renderPage();
  await screen.findByTestId('graph');
  fireEvent.click(screen.getByRole('button',{name:'Danh mục'}));
  const table=screen.getByRole('table',{name:'Bảng danh mục dịch vụ'});
  fireEvent.click(within(table).getByRole('button',{name:'Lưu lượng (RPS)'}));
  expect(within(table).getByRole('columnheader',{name:/Lưu lượng/})).toHaveAttribute('aria-sort','descending');
  const rows=within(table).getAllByRole('row');
  expect(rows[rows.length-1]).toHaveTextContent('postgres');
  fireEvent.click(screen.getByRole('button',{name:'Xem chi tiết postgres'}));
  expect(screen.getByRole('complementary',{name:'Chi tiết topology'})).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:'Đóng chi tiết'}));
  fireEvent.change(screen.getByRole('textbox',{name:'Tìm dịch vụ'}),{target:{value:'absent'}});
  expect(screen.getByText('Không có dịch vụ nào khớp bộ lọc.')).toBeVisible();
});
it('shows the supported catalog apps and hides unavailable descriptors from an older server',async()=>{
  vi.mocked(fetchCloudScopes).mockResolvedValue([scopeFixture,{...scopeFixture,application_id:'hotel-reservation',display_name:'Hotel Reservation'},{...scopeFixture,application_id:'social-network',display_name:'Social Network'},{...scopeFixture,application_id:'astronomy-shop',display_name:'Astronomy Shop',capabilities:{runtime:'unavailable'}}]);
  renderPage();
  const select=await screen.findByRole('combobox',{name:'Ứng dụng'});
  await screen.findByRole('option',{name:'Hotel Reservation'});
  expect(within(select).getAllByRole('option').map(option=>option.getAttribute('value'))).toEqual(['k8s-incident-agent-local','hotel-reservation','social-network']);
});
