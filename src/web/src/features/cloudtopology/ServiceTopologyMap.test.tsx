import {expect,it,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {ServiceTopologyMap} from './ServiceTopologyMap';
import {cloudFixture} from './fixtures';
const graphState=vi.hoisted(()=>({nodes:[] as any[]}));
it('clears the selection on Escape and leaves details to the page',()=>{
  const clear=vi.fn();
  render(<MemoryRouter><ServiceTopologyMap snapshot={cloudFixture} selectedId={cloudFixture.nodes[0].id} selectedEdgeId={null} impact={null} onSelectNode={vi.fn()} onSelectEdge={vi.fn()} onClear={clear}/></MemoryRouter>);
  expect(screen.queryByRole('complementary')).toBeNull();
  fireEvent.keyDown(screen.getByRole('button',{name:'Vừa khung'}),{key:'Escape'});
  expect(clear).toHaveBeenCalled();
});
vi.mock('@xyflow/react',async()=>{const actual=await vi.importActual<any>('@xyflow/react');return {...actual,ViewportPortal:({children}:any)=><div>{children}</div>,ReactFlow:({nodes,edges,onNodeClick,onEdgeClick,onNodesChange,children}:any)=>{
  graphState.nodes=nodes;
  return <div><button onClick={()=>onNodesChange([{id:nodes[0].id,type:'dimensions',dimensions:{width:232,height:96}}])}>Measure service</button>{nodes.filter((n:any)=>!n.hidden).map((n:any)=><button key={n.id} onClick={()=>onNodeClick({},n)}>{n.data.node.display_name}</button>)}<svg>{edges.filter((e:any)=>!e.hidden).map((e:any)=><g key={e.id} tabIndex={0} role="button" aria-label={'Liên kết '+e.id} onClick={event=>onEdgeClick(event,e)}><path /></g>)}</svg>{children}</div>;
},Background:()=>null,Controls:()=>null,MiniMap:()=>null,Panel:({children}:any)=><div>{children}</div>};});
it.each(['edge selection','filtering'])('preserves measured node dimensions across %s',mode=>{
  const props={snapshot:cloudFixture,selectedId:null,selectedEdgeId:null,impact:null,onSelectNode:vi.fn(),onSelectEdge:vi.fn(),onClear:vi.fn()};
  const view=render(<MemoryRouter><ServiceTopologyMap {...props}/></MemoryRouter>);
  fireEvent.click(screen.getByRole('button',{name:'Measure service'}));
  expect(graphState.nodes.find(n=>n.id===cloudFixture.nodes[0].id)?.measured).toEqual({width:232,height:96});
  view.rerender(<MemoryRouter><ServiceTopologyMap {...props} selectedEdgeId={mode==='edge selection'?'calls':null} visibleIds={mode==='filtering'?new Set([cloudFixture.nodes[0].id]):undefined}/></MemoryRouter>);
  expect(graphState.nodes.find(n=>n.id===cloudFixture.nodes[0].id)?.measured).toEqual({width:232,height:96});
});
it('focuses the SVG edge wrapper before dispatching a pointer selection',()=>{
  let focusAtSelection:Element|null=null;
  const select=vi.fn(()=>{focusAtSelection=document.activeElement;});
  render(<MemoryRouter><ServiceTopologyMap snapshot={cloudFixture} selectedId={null} selectedEdgeId={null} impact={null} onSelectNode={vi.fn()} onSelectEdge={select} onClear={vi.fn()}/></MemoryRouter>);
  const edge=screen.getByRole('button',{name:'Liên kết calls'});
  // Pointer clicks on an edge path do not automatically focus the SVG wrapper.
  fireEvent.click(edge.querySelector('path')!);
  expect(select).toHaveBeenCalledWith('calls');
  expect(focusAtSelection).toBe(edge);
  expect(edge).toHaveFocus();
});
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
