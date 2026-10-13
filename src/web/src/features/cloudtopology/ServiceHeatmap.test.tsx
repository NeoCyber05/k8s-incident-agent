import {expect,it,vi} from 'vitest';
import {fireEvent,render,screen,within} from '@testing-library/react';
import {ServiceHeatmap} from './ServiceHeatmap';
import {cloudFixture} from './fixtures';

it('groups by tier, colours cells by threshold and selects by service name',()=>{
  const select=vi.fn();
  const base=cloudFixture.nodes[0];
  const api={...base,metrics:{...base.metrics,error_ratio:{...base.metrics.error_ratio,value:.2}}};
  render(<ServiceHeatmap nodes={[api,...cloudFixture.nodes.slice(1)]} selectedId={null} onSelect={select}/>);
  const matrix=screen.getByRole('table',{name:'Ma trận sức khỏe dịch vụ'});
  expect(within(matrix).getByText(/Dữ liệu \/ Cache/)).toBeVisible();
  expect(within(matrix).getByText('20.0%')).toHaveAttribute('data-level','critical');
  fireEvent.click(within(matrix).getByRole('button',{name:'postgres'}));
  expect(select).toHaveBeenCalledWith('postgres');
});
it('shows an empty state when the filter matches nothing',()=>{
  render(<ServiceHeatmap nodes={[]} selectedId={null} onSelect={vi.fn()}/>);
  expect(screen.getByText('Không có dịch vụ khớp bộ lọc.')).toBeVisible();
});
