import {expect,it,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {TopologyDetails} from './TopologyDetails';
import {cloudFixture,recoveredWithOpenIncidentFixture} from './fixtures';
it('opens a drawer with the dependency strip on the health tab',()=>{
  render(<MemoryRouter><TopologyDetails snapshot={cloudFixture} node={cloudFixture.nodes[1]} edge={null} impact={null} onClose={vi.fn()}/></MemoryRouter>);
  expect(screen.getByRole('complementary',{name:'Chi tiết topology'})).toHaveClass('ui-peek');
  expect(screen.getByRole('heading',{name:'sample-service'})).toBeVisible();
  expect(screen.getByRole('navigation',{name:'Chuỗi phụ thuộc'})).toHaveTextContent('k8s-incident-agent-api');
});
it('shows recovered health and incident context without claiming RCA',()=>{
  const close=vi.fn(),node=recoveredWithOpenIncidentFixture.nodes[1];
  render(<MemoryRouter><TopologyDetails snapshot={recoveredWithOpenIncidentFixture} node={node} edge={null} impact={null} onClose={close}/></MemoryRouter>);
  expect(screen.getByText('Hoạt động')).toBeVisible();
  fireEvent.click(screen.getByRole('tab',{name:/Sự cố \/ RCA/}));
  expect(screen.getByRole('link',{name:'Recovered sample error'})).toHaveAttribute('href','/incidents/fixture-open');
  fireEvent.keyDown(screen.getByRole('complementary'),{key:'Escape'});
  expect(close).toHaveBeenCalled();
});
it('shows upstream and downstream evidence and resets tabs when selecting another service',()=>{
  const props={snapshot:cloudFixture,node:cloudFixture.nodes[0],edge:null,impact:null,onClose:vi.fn()};
  const view=render(<MemoryRouter initialEntries={['/cloud-topology?window=15m&depth=3']}><TopologyDetails {...props}/></MemoryRouter>);
  fireEvent.click(screen.getByRole('tab',{name:'Kết nối'}));
  expect(screen.getByText('calls · Quan sát · tempo_metrics')).toBeVisible();
  expect(screen.getByText('depends_on · Khai báo · catalog')).toBeVisible();
  expect(screen.getByRole('link',{name:'postgres'})).toHaveAttribute('href',expect.stringContaining('service=postgres'));
  expect(screen.getByRole('link',{name:'postgres'})).toHaveAttribute('href',expect.stringContaining('window=15m&depth=3'));
  fireEvent.keyDown(screen.getByRole('tab',{name:'Kết nối'}),{key:'ArrowLeft'});
  expect(screen.getByRole('tab',{name:'Sức khỏe'})).toHaveFocus();
  fireEvent.click(screen.getByRole('tab',{name:'Kết nối'}));
  view.rerender(<MemoryRouter><TopologyDetails {...props} node={cloudFixture.nodes[2]}/></MemoryRouter>);
  expect(screen.getByRole('tab',{name:'Sức khỏe'})).toHaveAttribute('aria-selected','true');
  expect(screen.getByText('Chưa có chỉ số gắn với dịch vụ này.')).toBeVisible();
});
