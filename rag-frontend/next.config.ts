import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  experimental: {
    //next dev/build AGENTS.md'ye yapay zeka araçları için "yükseltme hatırlatmalarına uy" bloğu yazmasın
    //Yükseltmeleri Dependabot ve kullanıcı kararı yönetiyor (notes2.md); "nextjs-agent-rules" bloğu kalıyor
    agentUpgrade: false,
  },
};

export default nextConfig;
