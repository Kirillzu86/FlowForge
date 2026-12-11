import { describe, expect, it } from 'vitest';
import { localDetectCycles } from './client';

describe('localDetectCycles', () => {
  it('validates a linear acyclic graph', () => {
    const nodes = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
    const edges = [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'c' },
    ];
    const result = localDetectCycles(nodes, edges);
    expect(result.is_valid).toBe(true);
    expect(result.has_cycle).toBe(false);
    expect(result.cycle_nodes).toEqual([]);
  });

  it('detects a cycle and returns cycle nodes', () => {
    const nodes = [{ id: 'a' }, { id: 'b' }];
    const edges = [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'a' },
    ];
    const result = localDetectCycles(nodes, edges);
    expect(result.is_valid).toBe(false);
    expect(result.has_cycle).toBe(true);
    expect(result.cycle_nodes).toEqual(expect.arrayContaining(['a', 'b']));
  });
});
