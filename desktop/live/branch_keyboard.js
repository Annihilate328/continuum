(function () {
  'use strict';

  function move(layers, current, key, mode) {
    if (key === 'Home') return layers[0][0];
    if (key === 'End') {
      const lastLayer = layers[layers.length - 1];
      return lastLayer[lastLayer.length - 1];
    }

    let step;
    switch (key) {
      case 'ArrowUp':
      case 'ArrowLeft':
        step = -1;
        break;
      case 'ArrowDown':
      case 'ArrowRight':
        step = 1;
        break;
      default:
        return current;
    }

    const verticalKey = key === 'ArrowUp' || key === 'ArrowDown';
    if (mode === 'list' && !verticalKey) return current;

    const layerIndex = layers.findIndex((layer) => layer.includes(current));
    const layer = layers[layerIndex];
    const nodeIndex = layer.indexOf(current);
    const adjacentLayer = layers[layerIndex + step];

    if (mode === 'list') {
      const adjacentNode = layer[nodeIndex + step];
      if (adjacentNode !== undefined) return adjacentNode;
      if (!adjacentLayer) return current;
      return adjacentLayer[step < 0 ? adjacentLayer.length - 1 : 0];
    }

    const acrossLayers = mode === 'vertical' ? verticalKey : !verticalKey;
    if (!acrossLayers) return layer[nodeIndex + step] ?? current;
    if (!adjacentLayer) return current;
    return adjacentLayer[Math.min(nodeIndex, adjacentLayer.length - 1)];
  }

  window.BranchKeys = { move };
}());
