import {expect,it,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {ServiceTopologyMap} from './ServiceTopologyMap';
import {cloudFixture} from './fixtures';
vi.mock('@xyflow/react',async()=>{const actual=await vi.importActual<any>('@xyflow/react');return {...actual,ReactFlow:({nodes,onNodeClick,children}:any)=><div>{nodes.filter((n:any)=>!n.hidden).map((n:any)=><button key={n.id} onClick={()=>onNodeClick({},n)}>{n.data.node.display_name}</button>)}{children}</div>,Background:()=>null,Controls:()=>null,MiniMap:()=>null,Panel:({children}:any)=><div>{children}</div>};});
it('selects canonical nodes and exposes controls with a filter empty state',()=>{
  const select=vi.fn();
  const props={snapshot:cloudFixture,selectedId:null,selectedEdgeId:null,impact:null,onSelectNode:select,onSelectEdge:vi.fn(),onClear:vi.fn()};
  const view=render(<MemoryRouter><ServiceTopologyMap {...props}/></MemoryRouter>);
  fireEvent.click(screen.getByRole('button',{name:'sample-service'}));
  expect(select).toHaveBeenCalledWith(cloudFixture.nodes[1].id);
  expect(screen.getByRole('button',{name:'Vừa khung'})).toBeVisible();
  view.rerender(<MemoryRouter><ServiceTopologyMap {...props} visibleIds={new Set()}/></MemoryRouter>);
  expect(screen.getByText('Không có dịch vụ khớp bộ lọc.')).toBeVisible();
});
