import {useEffect,useRef,useState} from 'react';

type Series=Record<string,(number|null)[]>;

// Keeps the last `size` samples per scope, one per distinct snapshot stamp
// (generated_at). Sparklines use real polls and retain gaps as null values.
export function useRollingSeries(scopeKey:string|undefined,stamp:string|undefined,sample:Record<string,number|null>|null,size=12):Series{
  const [state,setState]=useState<{key?:string;stamps:string[];series:Series}>({stamps:[],series:{}});
  const latest=useRef(sample);
  latest.current=sample;
  useEffect(()=>{
    const point=latest.current;
    const limit=Number.isFinite(size)?Math.max(1,Math.floor(size)):12;
    setState(prev=>{
      const scoped=prev.key===scopeKey?prev:{key:scopeKey,stamps:[] as string[],series:{} as Series};
      const base=scoped.stamps.length>limit?{
        ...scoped,stamps:scoped.stamps.slice(-limit),
        series:Object.fromEntries(Object.entries(scoped.series).map(([key,values])=>[key,values.slice(-limit)]))
      }:scoped;
      // A scope transition resets history even while its request has no snapshot.
      if(!scopeKey||!stamp||!point||base.stamps.includes(stamp))return base;
      const stamps=[...base.stamps,stamp].slice(-limit);
      const keys=new Set([...Object.keys(base.series),...Object.keys(point)]);
      const series:Series={};
      for(const key of keys){
        const history=base.series[key]??Array(base.stamps.length).fill(null);
        series[key]=[...history,point[key]??null].slice(-limit);
      }
      return {key:scopeKey,stamps,series};
    });
  },[scopeKey,stamp,size]);
  return state.key===scopeKey?state.series:{};
}
