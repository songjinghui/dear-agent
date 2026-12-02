export function ChatLinkOption({ content, disabled }: { content: string; disabled?: boolean }) {
  return <>
    {/https?:\/\//i.test(content) && <label className="chat-link-option"><input name="read_links" type="checkbox" defaultChecked disabled={disabled} />
    <span>读取消息中的公开链接并加入当前对话<small>最多 3 个；只读正文/字幕，不自动调用付费转写。可取消勾选。</small></span>
    </label>}
  </>;
}
