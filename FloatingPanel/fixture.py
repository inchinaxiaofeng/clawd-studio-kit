"""Exercise the installed page layout without using the service or any user data."""
import ast
from pathlib import Path

source = Path('../scripts/agy-hud-web').read_text()
page = next(ast.literal_eval(n.value) for n in ast.parse(source).body
            if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'HTML_PAGE')
assert '<head>' in page
print(page.replace('<head>', '''<head>
<meta http-equiv="Content-Security-Policy" content="connect-src 'none'">
<script>
const example = {
 sessions: [{id:'example', source:'codex', task:'测试会话', workspace:'Project', status:'RUNNING'}],
 todos: ['核对首页文案', '优化卡片间距', '提交测试记录', '整理图标', '测试窄屏布局', '更新说明文档', '运行测试'].map(
   (title, i) => ({id:i+1,title,priority:i===6?'P2':'P1',status:i===6?'done':'todo',is_daily:i===5}))
};
window.fetch = async (url, opts) => {
 if (url === '/api/todo/add') example.todos.push({id:8,title:JSON.parse(opts.body).title,priority:'P1',status:'todo'});
 if (url === '/api/todo/toggle') example.todos.find(t => t.id === JSON.parse(opts.body).id).status='done';
 return {ok:true,json:async () => example};
};
</script>''', 1))
