import { expect,it,vi } from 'vitest';
import { render,screen } from '@testing-library/react';
import { MemoryRouter,Routes,Route,useLocation } from 'react-router-dom';
import { MapPage } from './MapPage';
vi.mock('../livemap/LiveMapPage',()=>({LiveMapPage:()=> <div>Field</div>}));
vi.mock('../cloudtopology/CloudTopologyPage',()=>({CloudTopologyPage:()=> <select aria-label="Ứng dụng"/>}));
const Location=()=> {const location=useLocation();return <output data-testid="location">{location.pathname+location.search+location.hash}</output>;};
it('renders only the field map and keeps ITS deep links',async()=>{
  render(<MemoryRouter initialEntries={['/map?node=CB-01']}><MapPage/><Location/></MemoryRouter>);
  expect(await screen.findByText('Field')).toBeVisible();
  expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
  expect(screen.getByTestId('location').textContent).toContain('node=CB-01');
});

it('redirects old cloud links to the dedicated route preserving scope and focus',async()=>{
  render(<MemoryRouter initialEntries={['/map?view=cloud&application_id=hotel-reservation&environment=benchmark&namespace=test-hotel-reservation&service=geo&depth=2&window=15m#details']}><Routes><Route path="/map" element={<MapPage/>}/><Route path="/cloud-topology" element={<Location/>}/></Routes></MemoryRouter>);
  const location=await screen.findByTestId('location');
  expect(location.textContent).toBe('/cloud-topology?application_id=hotel-reservation&environment=benchmark&namespace=test-hotel-reservation&service=geo&depth=2&window=15m#details');
});
