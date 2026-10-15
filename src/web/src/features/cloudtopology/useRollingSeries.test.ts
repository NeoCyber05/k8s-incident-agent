import {expect,it} from 'vitest';
import {renderHook} from '@testing-library/react';
import {useRollingSeries} from './useRollingSeries';

it('forgets old scope history even when the intervening scope has no snapshot',()=>{
  type Props={key:string;stamp:string|undefined;sample:Record<string,number|null>|null};
  const initialProps:Props={key:'a',stamp:'1',sample:{n:1}};
  const {result,rerender}=renderHook(({key,stamp,sample}:Props)=>useRollingSeries(key,stamp,sample),{initialProps});
  rerender({key:'a',stamp:'2',sample:{n:2}});
  rerender({key:'b',stamp:undefined,sample:null});
  expect(result.current).toEqual({});
  rerender({key:'a',stamp:'2',sample:{n:9}});
  expect(result.current.n).toEqual([9]);
});

it('trims immediately when the history limit shrinks without a new poll',()=>{
  const {result,rerender}=renderHook(({stamp,size})=>useRollingSeries('a',stamp,{n:Number(stamp)},size),{initialProps:{stamp:'1',size:5}});
  for(let i=2;i<=5;i++)rerender({stamp:String(i),size:5});
  rerender({stamp:'5',size:2});
  expect(result.current.n).toEqual([4,5]);
});

it('appends one point per new snapshot stamp and resets on scope change',()=>{
  const {result,rerender}=renderHook(({k,s,v})=>useRollingSeries(k,s,{n:v}),{initialProps:{k:'a',s:'t1',v:1}});
  rerender({k:'a',s:'t1',v:1});
  rerender({k:'a',s:'t2',v:2});
  expect(result.current.n).toEqual([1,2]);
  rerender({k:'b',s:'t3',v:9});
  expect(result.current.n).toEqual([9]);
});
it('keeps only the newest points',()=>{
  const {result,rerender}=renderHook(({s,v})=>useRollingSeries('a',s,{n:v},3),{initialProps:{s:'0',v:0}});
  for(let i=1;i<5;i++)rerender({s:String(i),v:i});
  expect(result.current.n).toEqual([2,3,4]);
});
it('keeps missing metrics as null gaps in the aligned history',()=>{
  type Props={s:string;p:Record<string,number|null>};
  const initialProps:Props={s:'1',p:{requests:0,error_ratio:.02}};
  const {result,rerender}=renderHook(({s,p}:Props)=>useRollingSeries('a',s,p),{initialProps});
  rerender({s:'2',p:{requests:4}});
  expect(result.current.requests).toEqual([0,4]);
  expect(result.current.error_ratio).toEqual([.02,null]);
});
