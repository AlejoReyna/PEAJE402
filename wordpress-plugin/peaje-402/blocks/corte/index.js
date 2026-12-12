/* Bloque "Corte de pago": marca dónde termina lo gratis para personas. Sin compilación. */
(function (blocks, element, blockEditor) {
  var el = element.createElement;
  blocks.registerBlockType('peaje402/corte', {
    apiVersion: 2,
    title: 'Corte de pago',
    description: 'Lo que va debajo de este bloque es de pago para personas (Peaje 402).',
    icon: 'lock',
    category: 'design',
    supports: { multiple: false, html: false },
    edit: function () {
      var props = blockEditor.useBlockProps ? blockEditor.useBlockProps({ className: 'peaje402-corte' }) : { className: 'peaje402-corte' };
      return el('div', props, el('span', null, 'Corte de pago · lo de abajo es de pago para personas'));
    },
    save: function () { return null; }
  });
})(window.wp.blocks, window.wp.element, window.wp.blockEditor || {});
