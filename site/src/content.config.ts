// 文档集合：src/content/docs/<语言>/<名字>.md。条目编号是「语言/名字」，如 zh/wifi、en/wifi。
import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';
import { z } from 'astro/zod';

export const GROUPS = ['start', 'use', 'integrate', 'develop', 'reference'] as const;

const docs = defineCollection({
  // 编号就是去掉 .md 的相对路径（glob 默认会把 zh/index 缩成 zh，这里不要）
  loader: glob({ base: './src/content/docs', pattern: '*/*.md', generateId: ({ entry }) => entry.replace(/\.md$/, '') }),
  schema: z.object({
    title: z.string().min(1),
    summary: z.string().min(1),
    group: z.enum(GROUPS),
    order: z.number().int(),
  }),
});

export const collections = { docs };
