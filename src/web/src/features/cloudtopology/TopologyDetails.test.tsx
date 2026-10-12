import {expect,it,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {TopologyDetails} from './TopologyDetails';
import {recoveredWithOpenIncidentFixture} from './fixtures';
it('shows recovered health and incident context without claiming RCA',()=>{
  const close=vi.fn(),node=recoveredWithOpenIncidentFixture.nodes[1];
  render(<MemoryRouter><TopologyDetails snapshot={recoveredWithOpenIncidentFixture} node={node} edge={null} impact={null} onClose={close}/></MemoryRouter>);
  expect(screen.getByText('Hoạt động')).toBeVisible();
  expect(screen.getByRole('link',{name:'Recovered sample error'})).toHaveAttribute('href','/incidents/fixture-open');
  fireEvent.keyDown(screen.getByRole('complementary'),{key:'Escape'});
  expect(close).toHaveBeenCalled();
});
