import { expect,it,vi,beforeEach } from 'vitest';
import { fireEvent,render,screen } from '@testing-library/react';
import { QueryClient,QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { CloudTopologyPage } from './CloudTopologyPage';
import { fetchCloudScopes,fetchCloudTopology } from './api';
import { cloudFixture,scopeFixture } from './fixtures';
vi.mock('./api',()=>({fetchCloudScopes:vi.fn(),fetchCloudTopology:vi.fn()}));
vi.mock('./ServiceTopologyMap',()=>({ServiceTopologyMap:({snapshot}:any)=> <div data-testid="graph">{snapshot.scope.application_id}</div>}));
beforeEach(()=>{vi.mocked(fetchCloudScopes).mockResolvedValue([scopeFixture,{...scopeFixture,application_id:'other',display_name:'Other',namespace:'ns'}]);vi.mocked(fetchCloudTopology).mockResolvedValue(cloudFixture);});
const renderPage=(url='/map?view=cloud')=>render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><MemoryRouter initialEntries={[url]}><CloudTopologyPage/></MemoryRouter></QueryClientProvider>);
it('offers scopes and explains partial sources',async()=>{
  renderPage();
  expect(await screen.findByRole('combobox',{name:'Ứng dụng'})).toBeVisible();
  expect(await screen.findByTestId('graph')).toHaveTextContent('aiops-its-local');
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
  renderPage('/map?view=cloud&application_id=missing');
  expect(await screen.findByText('Không tìm thấy scope trong liên kết.')).toBeVisible();
});
