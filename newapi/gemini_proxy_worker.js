export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    
    // 修改请求主机目标为谷歌官方的 Gemini 接口
    url.host = 'generativelanguage.googleapis.com';

    // 基于用户的原始请求构建发向谷歌的新请求
    const newRequest = new Request(url.toString(), {
      headers: request.headers,
      method: request.method,
      body: request.body,
      redirect: 'follow'
    });

    // 转发请求并拿回结果
    const response = await fetch(newRequest);
    
    // 添加允许跨域的头信息，防止由于你的本地服务去请求而因为跨域被浏览器拦截
    const headers = new Headers(response.headers);
    headers.set('Access-Control-Allow-Origin', '*');
    headers.set('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS');
    headers.set('Access-Control-Allow-Headers', '*');
    
    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: headers
    });
  }
}
