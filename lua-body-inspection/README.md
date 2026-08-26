Lua Body Inspection demo

Goal
----
Implement an Envoy Lua HTTP filter that reads the POST JSON body, extracts the "name" field,
and rejects the request with 403 if the name equals "blocked".

Files created
-------------
- lua-body-inspection-patch.yaml     -> EnvoyPatchPolicy that injects buffer + Lua filter
- lua-body-inspection-route.yaml    -> HTTPRoute to expose POST /lua-body-test -> httpbin:80
- blocked.json                      -> sample blocked request body
- allowed.json                      -> sample allowed request body

How this demo works
-------------------
1. Apply the route and the policy to the cluster (see commands below).
2. Port-forward the Envoy Gateway service to a new local port (do not disturb existing port-forwards).
3. Use curl to post the JSON files and verify behavior.

Important notes / compatibility
------------------------------
- The exact API versions for EnvoyExtensionPolicy and HTTPRoute depend on the Envoy Gateway and
  Gateway API CRDs installed in your cluster. If these resources use different apiVersion/kind,
  adjust the YAMLs before applying.

- The Lua script attempts to use an available cjson/cjson.safe implementation for JSON parsing.
  If cjson is not available in your Envoy build, the script falls back to a simple pattern-based
  extractor for the "name" field. This fallback is intentionally minimal and safe for the demo.

- Envoy must buffer request bodies for the Lua filter to read the entire body at once. If the
  Envoy deployment in your cluster requires special configuration to enable request buffering,
  update the Gateway/Envoy configuration accordingly.

Apply & test (manual steps)
---------------------------
1) Validate YAMLs:
   kubectl apply --dry-run=server -f lua-body-inspection-patch.yaml
   kubectl apply --dry-run=server -f lua-body-inspection-route.yaml

2) Apply to the cluster:
   kubectl apply -f lua-body-inspection-route.yaml
   kubectl apply -f lua-body-inspection-patch.yaml

3) Verify resources:
   kubectl get httproute -n demo
   kubectl get envoypatchpolicy -n demo
   kubectl describe httproute lua-body-inspection -n demo
   kubectl describe envoypatchpolicy lua-body-inspection-patch -n demo

4) Port-forward the existing Envoy Gateway service on a NEW local port (example):
   kubectl port-forward -n envoy-gateway-system service/envoy-demo-eg-0d68e7be 18083:80

5) Test blocked (expected 403 and NOT reach httpbin):
   curl.exe -i -X POST \
     --data-binary "@D:\\Imesh\\Imesh-Demo\\lua-body-inspection\\blocked.json" \
     -H "Content-Type: application/json" \
     http://localhost:18083/lua-body-test

6) Test allowed (expected 200 and reaches httpbin upstream and NO X-User-Name header):
   curl.exe -i -X POST \
     --data-binary "@D:\\Imesh\\Imesh-Demo\\lua-body-inspection\\allowed.json" \
     -H "Content-Type: application/json" \
     http://localhost:18083/lua-body-test

What I'll provide after you allow me to apply and test
------------------------------------------------------
- The final YAMLs (already created here)
- kubectl describe output for EnvoyPatchPolicy (patch) and HTTPRoute
- Envoy logs showing extracted value and decision
- Exact curl commands used and actual HTTP statuses returned for both tests

If you want me to attempt applying these manifests and running the tests now, confirm and I'll
try to apply them and perform the validation steps (I will not modify any existing wasm or dynamic
module demo directories). If you prefer to review or adapt the YAMLs first, say so and I'll wait.
