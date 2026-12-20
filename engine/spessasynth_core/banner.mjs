export default {
  outputOptions: {
    banner: chunk => chunk.isEntry && chunk.fileName === 'index.js'
      ? '// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0). Changes include note ownership, source selection, tuning, release and restart.'
      : ''
  }
}
