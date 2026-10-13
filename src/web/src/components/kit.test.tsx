import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { KpiTile } from './KpiTile';
import { SegmentedControl } from './SegmentedControl';
import { SearchInput } from './SearchInput';
import { PeekPanel } from './PeekPanel';
import { useState } from 'react';
import { Sparkline } from './Sparkline';
import { useCountUp } from './useCountUp';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('useCountUp', () => {
  it('starts an interrupted animation from the currently displayed value', () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => { frames.push(callback); return frames.length; });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    vi.spyOn(performance, 'now').mockReturnValue(0);
    const { result, rerender } = renderHook(({ n }) => useCountUp(n), { initialProps: { n: 0 } });
    rerender({ n: 10 });
    act(() => frames.shift()?.(100));
    const current = result.current;
    frames.length = 0;
    rerender({ n: 20 });
    act(() => frames.shift()?.(0));
    expect(result.current).toBe(current);
  });
  it('seeds at the real value and jumps straight there under reduced motion', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const { result, rerender } = renderHook(({ n }) => useCountUp(n), { initialProps: { n: 5 } });
    expect(result.current).toBe(5);
    rerender({ n: 9 });
    expect(result.current).toBe(9);
  });

  it('preserves fractional KPI values under reduced motion', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const { result, rerender } = renderHook(({ n }) => useCountUp(n), { initialProps: { n: 1.25 } });
    rerender({ n: 2.75 });
    expect(result.current).toBe(2.75);
  });

  it('lands on the exact fractional target when animation completes', () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      frames.push(callback);
      return frames.length;
    });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    const { result, rerender } = renderHook(({ n }) => useCountUp(n), { initialProps: { n: 1.25 } });
    rerender({ n: 2.75 });
    const lastFrame = frames.shift();
    expect(lastFrame).toBeDefined();
    act(() => lastFrame?.(performance.now() + 400));
    expect(result.current).toBe(2.75);
  });
});

describe('Sparkline', () => {
  it('draws a labelled trend and skips missing points', () => {
    render(<Sparkline data={[1, null, 3, 2]} aria-label="Xu hướng" />);
    const svg = screen.getByRole('img', { name: 'Xu hướng' });
    expect(svg.querySelector('polyline')?.getAttribute('points')?.split(' ')).toHaveLength(3);
  });

  it('renders nothing for flat or too-short data instead of inventing a line', () => {
    const { container } = render(<><Sparkline data={[4, 4, 4]} aria-label="a" /><Sparkline data={[1]} aria-label="b" /></>);
    expect(container.querySelector('svg')).toBeNull();
  });
});

describe('KpiTile', () => {
  it('shows whole counts during an animation to an integer target', () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => { frames.push(callback); return frames.length; });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    const view = render(<KpiTile label="Dịch vụ" value={0} />);
    view.rerender(<KpiTile label="Dịch vụ" value={10} />);
    act(() => frames.shift()?.(performance.now() + 100));
    expect(view.container.querySelector('.ui-kpi-value')?.textContent).toMatch(/^\d+$/);
  });
  it('shows a skeleton instead of a number while loading, then a toned value with sparkline', () => {
    const view = render(<KpiTile label="Suy giảm" value={3} loading />);
    expect(screen.queryByText('3')).toBeNull();
    view.rerender(<KpiTile label="Suy giảm" value={3} tone="warn" foot="trên 8 dịch vụ" spark={[1, 2, 3]} sparkLabel="Xu hướng suy giảm" />);
    expect(screen.getByText('3')).toBeVisible();
    expect(screen.getByText('trên 8 dịch vụ')).toBeVisible();
    expect(screen.getByText('Suy giảm').closest('.ui-kpi')).toHaveAttribute('data-tone', 'warn');
    expect(screen.getByRole('img', { name: 'Xu hướng suy giảm' })).toBeInTheDocument();
  });

  it('renders an em dash when there is no value yet', () => {
    render(<KpiTile label="RPS" value={undefined} />);
    expect(screen.getByText('—')).toBeVisible();
  });

  it('retains decimal precision in numeric values', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    render(<KpiTile label="Latency" value={1.25} />);
    expect(screen.getByText('1,25')).toBeVisible();
  });
});

describe('SegmentedControl', () => {
  it('marks the active option and emits the chosen value', () => {
    const change = vi.fn();
    render(
      <SegmentedControl
        label="Cửa sổ"
        value="5m"
        onChange={change}
        options={[{ value: '1m', label: '1 phút' }, { value: '5m', label: '5 phút', count: 2 }]}
      />,
    );
    const group = screen.getByRole('group', { name: 'Cửa sổ' });
    expect(screen.getByRole('button', { name: /5 phút/ })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: '1 phút' }));
    expect(change).toHaveBeenCalledWith('1m');
    expect(group).toHaveTextContent('2');
  });
});

describe('SearchInput', () => {
  it('focuses search from an SVG graph target while preserving editable SVG ancestry', () => {
    render(<><svg><g tabIndex={0} role="button" aria-label="Cạnh graph"><path /></g></svg><div contentEditable suppressContentEditableWarning><svg><g tabIndex={0} role="button" aria-label="SVG trong ghi chú"><path /></g></svg></div><SearchInput value="" onChange={vi.fn()} placeholder="Tìm dịch vụ…" ariaLabel="Tìm dịch vụ" /></>);
    const search = screen.getByRole('textbox', { name: 'Tìm dịch vụ' });
    const edge = screen.getByRole('button', { name: 'Cạnh graph' });
    edge.focus();
    expect(edge).toHaveFocus();
    fireEvent.keyDown(edge, { key: '/' });
    expect(search).toHaveFocus();
    const notes = screen.getByRole('button', { name: 'SVG trong ghi chú' });
    notes.focus();
    fireEvent.keyDown(notes, { key: '/' });
    expect(notes).toHaveFocus();
  });
  function Harness() {
    const [value, setValue] = useState('');
    return <><button type="button">khác</button><div contentEditable role="textbox" aria-label="Ghi chú" /><SearchInput value={value} onChange={setValue} placeholder="Tìm dịch vụ…" ariaLabel="Tìm dịch vụ" /></>;
  }

  it('focuses on "/" outside editable fields and clears with the clear button', () => {
    render(<Harness />);
    const input = screen.getByRole('textbox', { name: 'Tìm dịch vụ' });
    const notes = screen.getByRole('textbox', { name: 'Ghi chú' });
    fireEvent.keyDown(notes, { key: '/' });
    expect(input).not.toHaveFocus();
    fireEvent.keyDown(document.body, { key: '/' });
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: 'geo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Xoá tìm kiếm' }));
    expect(input).toHaveValue('');
  });
});

describe('PeekPanel', () => {
  it('keeps newer external control focus when that control closes the drawer', () => {
    function ExternalDismissal() {
      const [open, setOpen] = useState(false);
      return <><button onClick={() => setOpen(true)}>Open details</button><button onClick={() => setOpen(false)}>Change context</button><PeekPanel open={open} title="Details" ariaLabel="Chi tiết" onClose={() => setOpen(false)}>Nội dung</PeekPanel></>;
    }
    render(<ExternalDismissal />);
    const trigger = screen.getByRole('button', { name: 'Open details' });
    trigger.focus(); fireEvent.click(trigger);
    const newerControl = screen.getByRole('button', { name: 'Change context' });
    newerControl.focus(); fireEvent.click(newerControl);
    expect(newerControl).toHaveFocus();
  });
  it.each(['initial edge', 'latest edge after node selection'])('restores the replacement SVG element for the %s', (mode) => {
    function ReplacedGraphOrigin() {
      const [selection, setSelection] = useState<string>();
      const [generation, setGeneration] = useState(0);
      return <><div className="react-flow"><button onClick={() => setSelection('node')}>Node</button><svg><g key={generation} className="react-flow__edge" data-id={'["scope","edge"]'} tabIndex={0} role="button" aria-label="Edge" onClick={() => setSelection('edge')}><path /></g></svg></div><button onClick={() => setGeneration(value => value + 1)}>Replace edge DOM</button><PeekPanel open={!!selection} title={selection} ariaLabel="Chi tiết" focusKey={selection} onClose={() => setSelection(undefined)}>Nội dung</PeekPanel></>;
    }
    render(<ReplacedGraphOrigin />);
    if (mode.startsWith('latest')) {
      const node = screen.getByRole('button', { name: 'Node' });
      node.focus(); fireEvent.click(node);
    }
    const original = screen.getByRole('button', { name: 'Edge' });
    original.focus(); fireEvent.click(original);
    expect(screen.getByRole('button', { name: 'Đóng chi tiết' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Replace edge DOM' }));
    expect(original.isConnected).toBe(false);
    const replacement = screen.getByRole('button', { name: 'Edge' });
    expect(replacement).not.toBe(original);
    fireEvent.keyDown(screen.getByRole('complementary'), { key: 'Escape' });
    expect(replacement).toHaveFocus();
  });
  it.each(['initial SVG origin', 'latest SVG origin after an HTML selection'])('restores the %s on Escape', (mode) => {
    function SvgSelections() {
      const [selection, setSelection] = useState<string>();
      return <><button onClick={() => setSelection('node')}>Chọn node</button><svg><g tabIndex={0} role="button" aria-label="Chọn cạnh SVG" onClick={() => setSelection('edge')}><path /></g></svg><PeekPanel open={!!selection} title={selection} ariaLabel="Chi tiết" focusKey={selection} onClose={() => setSelection(undefined)}>Nội dung</PeekPanel></>;
    }
    render(<SvgSelections />);
    if (mode.startsWith('latest')) {
      const node = screen.getByRole('button', { name: 'Chọn node' });
      node.focus(); fireEvent.click(node);
    }
    const edge = screen.getByRole('button', { name: 'Chọn cạnh SVG' });
    edge.focus();
    expect(edge).toHaveFocus();
    fireEvent.click(edge);
    expect(screen.getByRole('button', { name: 'Đóng chi tiết' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('complementary'), { key: 'Escape' });
    expect(screen.queryByRole('complementary')).toBeNull();
    expect(edge).toHaveFocus();
  });
  it('restores the latest external selection while keeping expansion across selections', () => {
    function Selections() {
      const [selection, setSelection] = useState<string>();
      return <><button onClick={() => setSelection('a')}>Chọn A</button><button onClick={() => setSelection('b')}>Chọn B</button><PeekPanel open={!!selection} title={selection} ariaLabel="Chi tiết" focusKey={selection} onClose={() => setSelection(undefined)}><button onClick={() => setSelection('c')}>Trong drawer</button></PeekPanel></>;
    }
    render(<Selections />);
    const a = screen.getByRole('button', { name: 'Chọn A' });
    a.focus(); fireEvent.click(a);
    fireEvent.click(screen.getByRole('button', { name: 'Mở rộng' }));
    const b = screen.getByRole('button', { name: 'Chọn B' });
    b.focus(); fireEvent.click(b);
    expect(screen.getByRole('button', { name: 'Đóng chi tiết' })).toHaveFocus();
    expect(screen.getByRole('complementary')).toHaveAttribute('data-expanded', 'true');
    const internal = screen.getByRole('button', { name: 'Trong drawer' });
    internal.focus(); fireEvent.click(internal);
    fireEvent.keyDown(screen.getByRole('complementary'), { key: 'Escape' });
    expect(b).toHaveFocus();
  });
  function Harness() {
    const [open, setOpen] = useState(false);
    const [revision, setRevision] = useState(0);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>Mở</button>
        <button type="button" onClick={() => setRevision((value) => value + 1)}>Cập nhật {revision}</button>
        <PeekPanel open={open} onClose={() => setOpen(false)} title="geo" eyebrow="Dịch vụ" ariaLabel="Chi tiết">
          <p>nội dung</p>
        </PeekPanel>
      </>
    );
  }

  it('focuses close on open, stays open across parent renders, expands, closes on Escape and restores focus', () => {
    render(<Harness />);
    const trigger = screen.getByRole('button', { name: 'Mở' });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole('button', { name: 'Đóng chi tiết' })).toHaveFocus();
    expect(screen.getByRole('heading', { name: 'geo' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Mở rộng' }));
    expect(screen.getByRole('complementary', { name: 'Chi tiết' })).toHaveAttribute('data-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Cập nhật 0' }));
    expect(screen.getByRole('complementary', { name: 'Chi tiết' })).toHaveAttribute('data-expanded', 'true');
    expect(trigger).not.toHaveFocus();
    fireEvent.keyDown(screen.getByRole('complementary', { name: 'Chi tiết' }), { key: 'Escape' });
    expect(screen.queryByRole('complementary')).toBeNull();
    expect(trigger).toHaveFocus();
  });
});
