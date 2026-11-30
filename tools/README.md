# tools

`three-entry.js`: 관리사무소 3D 현황이 쓰는 Three.js 묶음(`apt_server/static/vendor/three-bundle.js`)을
다시 만들 때 쓰는 입력 파일. 시연은 인터넷 없는 핫스팟이라 CDN 대신 저장소에 넣어 둔다.

```
npm install three@0.187.0 esbuild
npx esbuild tools/three-entry.js --bundle --format=esm --minify --legal-comments=eof \
    --outfile=apt_server/static/vendor/three-bundle.js
```
3D 화면에서 Three.js의 다른 기능을 쓰려면 `three-entry.js`의 export 목록에 이름을 더하고 다시 만든다.
