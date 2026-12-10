/** 移除思考块，同步调整可见块下标及固定版 pi-ai 的回放元数据。 */
export async function* visibleStream(stream, budget) {
  const indexes = new Map();
  let hasAnswer = false;
  for await (const chunk of stream) {
    budget.bytesLeft -= Buffer.byteLength(JSON.stringify(chunk));
    if (budget.bytesLeft < 0) throw new Error('JAC output budget exceeded');
    if (chunk.type === 'reasoning-delta'
        || (chunk.type === 'block-start' && chunk.blockType === 'reasoning')
        || (chunk.type === 'block-end' && chunk.block.type === 'reasoning')) continue;
    if (chunk.type === 'block-end' && chunk.block.type === 'text' && chunk.block.text.trim()) hasAnswer = true;
    if (chunk.type === 'finish') {
      if (chunk.reason.kind === 'stop' && !hasAnswer) throw new Error('JAC empty model answer');
      const replay = chunk.replayState;
      yield replay ? { ...chunk, replayState: {
        ...replay, blocks: replay.blocks.filter(block => block.type !== 'reasoning'),
      } } : chunk;
    } else if (chunk.index !== undefined) {
      if (chunk.type === 'block-start') indexes.set(chunk.index, indexes.size);
      if (!indexes.has(chunk.index)) throw new Error('JAC missing model block');
      yield { ...chunk, index: indexes.get(chunk.index) };
    } else {
      yield chunk;
    }
  }
}
