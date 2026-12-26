// SPDX-License-Identifier: GPL-3.0-or-later
// The block editor. Robuddy calls the functions of "editor", and gets messages through post().
// Programs do not run in here. See program.py.
"use strict";

const editor = (() => {
  let workspace = null;
  let saveTimer = 0;
  let loading = false;
  let dialogId = 0;
  const dialogs = new Map();

  const post = (type, data = {}) =>
    window.webkit.messageHandlers.robuddy.postMessage(JSON.stringify({type, ...data}));

  // Dialogs of the app in place of those of the browser.
  const ask = (kind, message, value, callback) => {
    const id = ++dialogId;
    dialogs.set(id, callback);
    post("dialog", {id, kind, message, value});
  };
  Blockly.dialog.setAlert((message, callback) => ask("alert", message, "", () => callback && callback()));
  Blockly.dialog.setConfirm((message, callback) => ask("confirm", message, "", (answer) => callback(answer !== null)));
  Blockly.dialog.setPrompt((message, value, callback) => ask("prompt", message, value, callback));

  // Shows the name of an animation. A tap opens the list of all animations in the app.
  class AnimationField extends Blockly.Field {
    constructor(value) {
      super(Blockly.Field.SKIP_SETUP);
      this.SERIALIZABLE = true;
      this.CURSOR = "pointer";
      this.setValue(value);
    }
    static fromJson(options) { return new this(options.value); }
    getText_() {
      const name = this.getValue().replace(/^anim_/, "").replaceAll("_", " ").trim();
      return name.charAt(0).toUpperCase() + name.slice(1) + " …";
    }
    showEditor_() {
      ask("animation", "", this.getValue(), (value) => { if (value) this.setValue(value); });
    }
  }
  Blockly.fieldRegistry.register("field_animation", AnimationField);

  const makeTheme = (dark) => Blockly.Theme.defineTheme(dark ? "robuddy-dark" : "robuddy-light", {
    name: dark ? "robuddy-dark" : "robuddy-light",
    base: Blockly.Themes.Zelos,
    blockStyles: Object.fromEntries(Object.entries({
      logic_blocks: "#26a269", math_blocks: "#26a269", text_blocks: "#26a269",
      loop_blocks: "#865e3c", variable_blocks: "#5e5c64", variable_dynamic_blocks: "#5e5c64",
    }).map(([name, colour]) => [name, {
      colourPrimary: colour,
      colourSecondary: Blockly.utils.colour.blend("#ffffff", colour, 0.25),
      colourTertiary: Blockly.utils.colour.blend("#000000", colour, 0.2),
    }])),
    fontStyle: {family: '"Adwaita Sans", Cantarell, sans-serif', weight: "600", size: 12},
    componentStyles: dark ? {
      workspaceBackgroundColour: "#1d1d20", toolboxBackgroundColour: "#2e2e32", toolboxForegroundColour: "#ffffff",
      flyoutBackgroundColour: "#36363a", flyoutForegroundColour: "#ffffff", flyoutOpacity: 1,
      scrollbarColour: "#77767b", scrollbarOpacity: 0.6,
    } : {
      workspaceBackgroundColour: "#ffffff", toolboxBackgroundColour: "#ebebed", toolboxForegroundColour: "#333338",
      flyoutBackgroundColour: "#f3f3f5", flyoutForegroundColour: "#333338", flyoutOpacity: 1,
      scrollbarColour: "#9a9996", scrollbarOpacity: 0.6,
    },
  });

  const save = () => Blockly.serialization.workspaces.save(workspace);

  const reportHistory = () => post("history", {
    undo: workspace.getUndoStack().length > 0,
    redo: workspace.getRedoStack().length > 0,
  });

  const onChange = (event) => {
    if (loading) return;
    reportHistory();
    if (event.isUiEvent) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => post("changed", {state: save()}), 300);
  };

  // Add a block that does nothing without a start block, and it is grayed out like in the runner.
  const addOrphanCheck = () => workspace.addChangeListener(Blockly.Events.disableOrphans);

  return {
    init({blocks, toolbox, messages, dark}) {
      Object.assign(Blockly.Msg, messages);
      Blockly.common.defineBlocksWithJsonArray(blocks);
      // Blockly's own "if" has a gear that adds parts to it. That is too much for beginners.
      delete Blockly.Blocks.controls_if;
      Blockly.common.defineBlocksWithJsonArray([{
        type: "controls_if",
        message0: "%{BKY_CONTROLS_IF_MSG_IF} %1", args0: [{type: "input_value", name: "IF0", check: "Boolean"}],
        message1: "%{BKY_CONTROLS_IF_MSG_THEN} %1", args1: [{type: "input_statement", name: "DO0"}],
        previousStatement: null, nextStatement: null, style: "logic_blocks",
      }]);
      workspace = Blockly.inject("editor", {
        toolbox,
        theme: makeTheme(dark),
        renderer: "zelos",
        media: "blockly/media/",
        sounds: false,
        trashcan: true,
        zoom: {controls: true, wheel: false, pinch: true, startScale: 0.75, minScale: 0.4, maxScale: 1.5},
        move: {scrollbars: true, drag: true, wheel: true},
      });
      // Give each category its color for the dot.
      for (const item of workspace.getToolbox().getToolboxItems()) {
        const row = item.getDiv() && item.getDiv().querySelector(".blocklyToolboxCategory");
        if (row) row.style.setProperty("--category-color", item.getColour ? item.getColour() : item.colour_);
      }
      addOrphanCheck();
      workspace.addChangeListener(onChange);
      new ResizeObserver(() => Blockly.svgResize(workspace)).observe(document.getElementById("editor"));
      post("initialized");
    },
    load(state) {
      clearTimeout(saveTimer);
      loading = true;
      let ok = true;
      try {
        Blockly.serialization.workspaces.load(state, workspace, {recordUndo: false});
      } catch (error) {
        console.error(error);
        workspace.clear();
        ok = false;
      }
      workspace.clearUndo();
      workspace.setScale(0.75);
      workspace.scroll(20, 20);
      // Blockly reports its changes later, so wait for those of the loading.
      setTimeout(() => { loading = false; reportHistory(); }, 100);
      if (!ok) post("unreadable");
    },
    save() {
      clearTimeout(saveTimer);
      return JSON.stringify(save());
    },
    setDark(dark) { workspace.setTheme(makeTheme(dark)); },
    undo(redo) { Blockly.hideChaff(); workspace.undo(redo); },
    highlight(id) { workspace.highlightBlock(id); },
    closeMenus() { Blockly.hideChaff(); },
    answer(id, value) {
      const callback = dialogs.get(id);
      dialogs.delete(id);
      if (callback) callback(value);
    },
  };
})();

window.addEventListener("load", () =>
  window.webkit.messageHandlers.robuddy.postMessage(JSON.stringify({type: "ready"})));
