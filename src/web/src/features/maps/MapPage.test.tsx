import { expect,it,vi } from 'vitest';
import { fireEvent,render,screen } from '@testing-library/react';
import { MemoryRouter,useLocation } from 'react-router-dom';
import { MapPage } from './MapPage';
import { AttentionContext } from '../attention/AttentionProvider';
vi.mock('../livemap/LiveMapPage',()=>({LiveMapPage:()=> <div>Field</div>}));
vi.mock('../cloudtopology/CloudTopologyPage',()=>({CloudTopologyPage:()=> <select aria-label="Ứng dụng"/>}));
const Location=()=> <output data-testid="location">{useLocation().search}</output>;
it('keeps field deep links when switching compact tabs',async()=>{
  render(<MemoryRouter initialEntries={['/map?node=CB-01']}><MapPage/><Location/></MemoryRouter>);
  expect(screen.getByRole('tab',{name:'Hiện trường ITS'})).toHaveAttribute('aria-selected','true');
  fireEvent.click(screen.getByRole('tab',{name:'Dịch vụ cloud'}));
  expect(await screen.findByRole('combobox',{name:'Ứng dụng'})).toBeVisible();
  expect(screen.getByTestId('location').textContent).toContain('node=CB-01');
  fireEvent.keyDown(screen.getByRole('tab',{name:'Dịch vụ cloud'}),{key:'ArrowLeft'});
  expect(screen.getByRole('tab',{name:'Hiện trường ITS'})).toHaveAttribute('aria-selected','true');
});

it('marks each map tab with the attention counts of its domain',()=>{
  const counts=(real:number,predictive:number)=>({real,predictive});
  const value={summary:{items:[],total:counts(1,2),byDomain:{its:counts(0,2),service:counts(1,0)}},isError:false,toasts:[],dismissToast:()=>undefined};
  render(<AttentionContext.Provider value={value}><MemoryRouter initialEntries={['/map']}><MapPage/></MemoryRouter></AttentionContext.Provider>);
  expect(screen.getByRole('tab',{name:/Hiện trường ITS/})).toContainElement(screen.getByRole('img',{name:'2 cảnh báo sớm'}));
  expect(screen.getByRole('tab',{name:/Dịch vụ cloud/})).toContainElement(screen.getByRole('img',{name:'1 sự cố'}));
});
