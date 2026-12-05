const MAGIC = "RTLMOD01";
const VERSION = 1;
const HEADER_BYTES = 40;
const NODE_BYTES = 24;

export interface CompletedModelRuntime {
  readonly featureCount: number;
  readonly treeCount: number;
  readonly nodeCount: number;
  predict(features: readonly number[]): number;
  predictWithLeaves?(features: readonly number[]): {probability:number; leaves:Float64Array};
  explainAgainst?(features: readonly number[], reference: readonly number[], actualLeaves?:Float64Array, referenceLeaves?:Float64Array): {difference:number; contributions:number[]};
}

function readMagic(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < 8; i += 1) out += String.fromCharCode(bytes[i] ?? 0);
  return out;
}

function sigmoid(value: number, scale: number): number {
  const z = scale * value;
  if (z >= 0) {
    const e = Math.exp(-z);
    return 1 / (1 + e);
  }
  const e = Math.exp(z);
  return e / (1 + e);
}

export function loadCompletedModelRuntime(buffer: ArrayBuffer): CompletedModelRuntime {
  const bytes = new Uint8Array(buffer);
  if (bytes.byteLength < HEADER_BYTES) throw new Error("completed model asset is truncated");
  if (readMagic(bytes) !== MAGIC) throw new Error("completed model asset magic mismatch");

  const view = new DataView(buffer);
  const version = view.getUint32(8, true);
  if (version !== VERSION) throw new Error(`unsupported completed model asset version: ${version}`);
  const featureCount = view.getUint32(12, true);
  const treeCount = view.getUint32(16, true);
  const nodeCount = view.getUint32(20, true);
  const sigmoidScale = view.getFloat64(24, true);
  const flags = view.getUint32(32, true);
  const averageOutput = (flags & 1) !== 0;
  const rootsOffset = HEADER_BYTES;
  const nodesOffset = rootsOffset + treeCount * 4;
  const expectedBytes = nodesOffset + nodeCount * NODE_BYTES;
  if (bytes.byteLength !== expectedBytes) {
    throw new Error(`completed model asset size mismatch: expected ${expectedBytes}, got ${bytes.byteLength}`);
  }

  const predictRaw = (features: readonly number[], leaves?:Float64Array): number => {
    if (features.length !== featureCount) {
      throw new Error(`completed model feature count mismatch: expected ${featureCount}, got ${features.length}`);
    }
    for (let i = 0; i < features.length; i += 1) {
      if (!Number.isFinite(features[i])) throw new Error(`completed model feature ${i} is non-finite`);
    }

    let total = 0;
    for (let tree = 0; tree < treeCount; tree += 1) {
      let node = view.getUint32(rootsOffset + tree * 4, true);
      let safety = 0;
      while (true) {
        if (node >= nodeCount) throw new Error(`completed model node index out of range: ${node}`);
        const offset = nodesOffset + node * NODE_BYTES;
        const type = view.getUint8(offset);
        const featureIndex = view.getUint8(offset + 1);
        const left = view.getInt32(offset + 4, true);
        const right = view.getInt32(offset + 8, true);
        const value = view.getFloat64(offset + 12, true);
        if (type === 1) {
          total += value;
          if(leaves)leaves[tree]=value;
          break;
        }
        if (type !== 0) throw new Error(`unsupported completed model node type: ${type}`);
        if (featureIndex >= featureCount) throw new Error(`completed model feature index out of range: ${featureIndex}`);
        node = features[featureIndex] <= value ? left : right;
        safety += 1;
        if (safety > 4096) throw new Error("completed model tree traversal exceeded safety bound");
      }
    }
    return averageOutput && treeCount > 0 ? total / treeCount : total;
  };

  // Compare actual tree paths with a real same-race runner. Each tree's exact
  // leaf difference is assigned to its first divergent split; this is a
  // reference-relative path decomposition, not SHAP or a causal estimate.
  const explainAgainst = (features:readonly number[], reference:readonly number[], actualLeaves?:Float64Array, referenceLeaves?:Float64Array) => {
    if(features.length!==featureCount||reference.length!==featureCount||!features.every(Number.isFinite)||!reference.every(Number.isFinite))throw new Error('invalid explanation vectors');
    const contributions=Array<number>(featureCount).fill(0);
    function leaf(node:number, values:readonly number[]):number {
      for(let step=0;step<4096;step++){
        if(node>=nodeCount||node<0)throw new Error('invalid explanation node');
        const offset=nodesOffset+node*NODE_BYTES, type=view.getUint8(offset), value=view.getFloat64(offset+12,true);
        if(type===1)return value;
        if(type!==0)throw new Error('invalid explanation type');
        const f=view.getUint8(offset+1);if(f>=featureCount)throw new Error('invalid explanation feature');
        node=view.getInt32(offset+(values[f]<=value?4:8),true);
      }throw new Error('explanation traversal bound');
    }
    const factor=sigmoidScale/(averageOutput&&treeCount>0?treeCount:1);
    for(let tree=0;tree<treeCount;tree++){
      let node=view.getUint32(rootsOffset+tree*4,true);
      for(let step=0;step<4096;step++){
        if(node>=nodeCount||node<0)throw new Error('invalid explanation node');
        const offset=nodesOffset+node*NODE_BYTES,type=view.getUint8(offset);
        if(type===1)break;
        if(type!==0)throw new Error('invalid explanation type');
        const f=view.getUint8(offset+1), threshold=view.getFloat64(offset+12,true);
        if(f>=featureCount)throw new Error('invalid explanation feature');
        const a=view.getInt32(offset+(features[f]<=threshold?4:8),true), b=view.getInt32(offset+(reference[f]<=threshold?4:8),true);
        if(a!==b){const cached=actualLeaves?.length===treeCount&&referenceLeaves?.length===treeCount; contributions[f]+=(cached?actualLeaves![tree]-referenceLeaves![tree]:leaf(a,features)-leaf(b,reference))*factor;break;}
        node=a;
      }
    }
    return {difference:contributions.reduce((a,b)=>a+b,0),contributions};
  };
  function probability(raw:number):number {
    const p=sigmoid(raw,sigmoidScale);
    if(!Number.isFinite(p))throw new Error('completed model produced a non-finite probability');
    return Math.min(1-1e-6,Math.max(1e-6,p));
  }
  return {
    explainAgainst,
    predictWithLeaves(features:readonly number[]){const leaves=new Float64Array(treeCount);return {probability:probability(predictRaw(features,leaves)),leaves};},
    featureCount,
    treeCount,
    nodeCount,
    predict(features: readonly number[]): number {
      return probability(predictRaw(features));
    },
  };
}
