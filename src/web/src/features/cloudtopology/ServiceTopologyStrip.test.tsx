import {expect,it} from 'vitest';
import {render,screen,within} from '@testing-library/react';
import {ServiceTopologyStrip} from './ServiceTopologyStrip';
import {cloudFixture} from './fixtures';

const name=(id:string)=><span>{cloudFixture.nodes.find(n=>n.id===id)?.display_name??id}</span>;

it('lists upstream callers and downstream dependencies around the focus',()=>{
  render(<ServiceTopologyStrip snapshot={cloudFixture} node={cloudFixture.nodes[0]} renderService={name}/>);
  const strip=screen.getByRole('navigation',{name:'Chuỗi phụ thuộc'});
  expect(within(strip).getByText('Không có')).toBeVisible();
  expect(within(strip).getByText('sample-service')).toBeVisible();
  expect(within(strip).getByText('postgres')).toBeVisible();
});
it('summarises neighbours beyond four',()=>{
  const hub=cloudFixture.nodes[0];
  const leaves=Array.from({length:6},(_,i)=>({...cloudFixture.nodes[1],id:'leaf-'+i,display_name:'leaf-'+i}));
  const edges=leaves.map(l=>({...cloudFixture.edges[0],id:'e-'+l.id,source:hub.id,target:l.id}));
  render(<ServiceTopologyStrip snapshot={{...cloudFixture,nodes:[hub,...leaves],edges}} node={hub} renderService={id=><span>{id}</span>}/>);
  expect(screen.getByText('+2 dịch vụ khác')).toBeVisible();
});
