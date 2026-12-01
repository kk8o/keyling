// 网页的中英两套文字：L('中文', 'English') 按当前语言取一句（同固件的 L()、配网页的 L()）。
// 只能在渲染时调用（组件里、函数里），不要在模块顶层求值，否则换语言后不会变。
// 本文件不 import 任何模块，谁都能用 L（包括 api.js），不会成环。
// 语言状态与切换在 store.js（S.lang、setLang）：这个浏览器选过就用它，没选过跟设备；store 换语言时调 _setCur。
let cur = 'zh';

export const L = (zh, en) => (cur === 'en' ? en : zh);
export const isEn = () => cur === 'en';

/** 只给 store.js 调：同步当前语言，并更新 <html lang> */
export function _setCur(lang) {
  cur = lang === 'en' ? 'en' : 'zh';
  document.documentElement.lang = cur === 'en' ? 'en' : 'zh-CN';
}
