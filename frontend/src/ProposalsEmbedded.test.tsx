// @vitest-environment jsdom
import React from 'react';
import {test,expect,vi,afterEach} from 'vitest';
import {render,screen,cleanup} from '@testing-library/react';
import {Proposals} from './Proposals';
import type {Workspace} from './api';
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const ws={version:5,records:[],rules:[],events:[],name:'Test',term:'Test'} as unknown as Workspace;
const ctx={calendar:{days:['Sunday'],start_hour:8,end_hour:18},records:[]};
const row=(id:string,text:string,reviewed:boolean)=>({id,input_version:5,stale:false,record:{text,origin:'parser',context:ctx,output:{decision:'ready',proposals:[],clarifications:[],unsupported:[]}},review:reviewed?{id:'r',record:{action:'dismiss',rationale:'x',rule_ids:[]}}:null});
function stub(){vi.stubGlobal('fetch',vi.fn(async(path:string)=>({ok:true,status:200,json:async()=>path.includes('/configuration')?{enabled:true,provider:'local',model:'jai'}:{proposals:[row('a','Waiting one',false),row('b','Done one',true)]}})));}

test('on the Constraints page only interpretations waiting for a decision are listed, and JSON import is hidden',async()=>{
 stub();
 render(<Proposals ws={ws} lang="en" refresh={vi.fn(async()=>{})} embedded/>);
 expect(await screen.findByText(/Waiting one/)).toBeTruthy();
 expect(screen.queryByText(/Done one/)).toBeNull();
 expect(screen.getByText(/Show reviewed \(1\)/)).toBeTruthy();
 expect(screen.queryByText('Import a candidate')).toBeNull();
});

test('with research tools on, the JSON import is available on the Constraints page',async()=>{
 stub();
 render(<Proposals ws={ws} lang="en" refresh={vi.fn(async()=>{})} embedded research/>);
 expect(await screen.findByText('Import a candidate')).toBeTruthy();
});

test('out-of-date interpretations are not counted as waiting and are folded away',async()=>{
 const stale={...row('c','Old one',false),input_version:3};
 vi.stubGlobal('fetch',vi.fn(async(path:string)=>({ok:true,status:200,json:async()=>path.includes('/configuration')?{enabled:true,provider:'local',model:'jai'}:{proposals:[row('a','Waiting one',false),stale]}})));
 render(<Proposals ws={ws} lang="en" refresh={vi.fn(async()=>{})} embedded/>);
 expect(await screen.findByText(/Waiting one/)).toBeTruthy();
 expect(screen.queryByText(/Old one/)).toBeNull();
 expect(screen.getByText(/Show out of date \(1\)/)).toBeTruthy();
});
