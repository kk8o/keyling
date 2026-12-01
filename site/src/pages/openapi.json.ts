// 设备接口定义 web/spec/openapi.json 原样提供下载（/openapi.json），接口参考页上有链接。
import fs from 'node:fs';
import { SPEC_FILE } from '../lib/api.mjs';

export function GET() {
  return new Response(fs.readFileSync(SPEC_FILE), { headers: { 'Content-Type': 'application/json; charset=utf-8' } });
}
