-- DadmodProbe: runtime evidence for dadmod character mods (UE4SS Lua). Never writes game files.
--  * logs the player character's skeletal mesh, skeleton, anim classes and materials whenever they change
--  * for every ~mods/**/info.json CharacterName, checks that PPCD_<Name> and SK_<Name> resolve from the mounted containers
--  * dumps a fresh .usmap once per session (mapping-file maintenance)
--  * OPT-IN runtime-only test: if ue4ss/Mods/DadmodProbe/apply_mesh.txt contains a character name, sets that mesh on the
--    live player mesh component (in memory only; nothing is saved) so skinning under native animation can be observed.
local LOG = "[DadmodProbe] "
local DIR = "ue4ss/Mods/DadmodProbe/"
local outPath = DIR .. "probe-log.txt"
local function write(line)
    print(LOG .. line .. "\n")
    local f = io.open(outPath, "a")
    if f then f:write(os.date("!%Y-%m-%dT%H:%M:%SZ") .. " " .. line .. "\n"); f:close() end
end
local function safe(fn, default)
    local ok, v = pcall(fn)
    if ok then return v end
    return default
end
local function valid(o) return o ~= nil and safe(function() return o:IsValid() end, false) end
local function name_of(o)
    if o == nil then return "nil" end
    return safe(function() if o:IsValid() then return o:GetFullName() end return "invalid" end, "?")
end
local function meshAssetOf(mesh)
    if mesh == nil then return nil end
    local a = safe(function() return mesh:GetSkeletalMeshAsset() end)
    if valid(a) then return a end
    a = safe(function() return mesh.SkinnedAsset end)
    if valid(a) then return a end
    return safe(function() return mesh.SkeletalMeshAsset end)
end
local function loadByPath(p)
    -- LoadAsset goes through the asset registry, which does not know assets from loose mod containers;
    -- fall back to the KismetSystemLibrary soft-path loader.
    -- NOTE: calling KismetSystemLibrary:LoadAsset_Blocking with a string crashed the game (2026-12-02); do not force loads.
    local o = safe(function() return LoadAsset(p) end)
    if valid(o) then return o, "LoadAsset" end
    return nil, "not loaded yet (loads when selected in the Locker)"
end
local function readAll(p)
    local f = io.open(p, "r"); if not f then return nil end
    local d = f:read("*a"); f:close(); return d
end

write("loaded; UE4SS probe active")

-- character names declared by installed slot mods (same discovery rule as Character Slots Loader)
local names = {}
do
    local h = io.popen('dir "..\\..\\Content\\Paks" /s /b /a-d 2>nul | findstr /i "\\\\info.json$"')
    if h then
        for p in h:lines() do
            local n = (readAll(p) or ""):match('"CharacterName"%s*:%s*"([^"]+)"')
            if n then names[#names + 1] = n; write("info.json CharacterName=" .. n .. " (" .. p .. ")") end
        end
        h:close()
    end
end
local applyName = (readAll(DIR .. "apply_mesh.txt") or ""):match("^%s*([%w_]+)")
if applyName then write("apply_mesh test requested for " .. applyName .. " (runtime only)") end

local function assetPath(n, prefix)
    return string.format("/Game/Pagoda/Characters/Player/ModdedCharacters/%s/%s_%s.%s_%s", n, prefix, n, prefix, n)
end
local checked = false
local function checkAssets()
    if checked then return end
    checked = true
    for _, n in ipairs(names) do
        for _, pre in ipairs({ "PPCD", "SK" }) do
            local p = assetPath(n, pre)
            local o = safe(function() return StaticFindObject(p) end)
            local how = "already-loaded"
            if not valid(o) then o, how = loadByPath(p) end
            write(string.format("asset %s -> %s (%s)", p, valid(o) and name_of(o) or "not loaded", how))
            if pre == "SK" and valid(o) then
                write("  skeleton=" .. name_of(safe(function() return o.Skeleton end)))
                write("  post_process_anim=" .. name_of(safe(function() return o.PostProcessAnimBlueprint end)))
                write("  physics_asset=" .. name_of(safe(function() return o.PhysicsAsset end)))
            end
        end
    end
end

local lastSig, applied, applyNote = "", false, nil
local function noteApply(m) if m ~= applyNote then applyNote = m; write("apply_mesh " .. applyName .. ": " .. m) end end
local function inspect()
    local players = FindAllOf("PagodaPlayerCharacter")
    if not players then return end
    for _, pc in ipairs(players) do
        if valid(pc) then
            local mesh = safe(function() return pc.Mesh end)
            local asset = meshAssetOf(mesh)
            if applyName and not applied and valid(mesh) then
                -- the mesh of a loose mod container is usually only in memory (loaded by the Locker), which LoadAsset
                -- cannot find; retry every pass until it is found and set, logging each outcome once
                local p = assetPath(applyName, "SK")
                local sk = safe(function() return StaticFindObject(p) end)
                if not valid(sk) then sk = loadByPath(p) end
                if valid(sk) then
                    local ok, err = pcall(function() mesh:SetSkeletalMeshAsset(sk) end)
                    if not ok then ok, err = pcall(function() mesh:SetSkeletalMesh(sk, false) end) end
                    applied = ok
                    noteApply(ok and "set" or ("failed: " .. tostring(err)))
                    asset = meshAssetOf(mesh)
                else
                    noteApply("SK asset not found (not loaded yet; retrying)")
                end
            end
            local n = mesh and safe(function() return mesh:GetNumMaterials() end, 0) or 0
            local sig = name_of(asset) .. "|" .. tostring(n)
            if sig ~= lastSig then
                lastSig = sig
                write("player=" .. name_of(pc))
                write("  mesh_asset=" .. name_of(asset))
                write("  skeleton=" .. name_of(asset and safe(function() return asset.Skeleton end)))
                write("  anim_instance=" .. name_of(mesh and safe(function() return mesh:GetAnimInstance() end)))
                write("  post_process_instance=" .. name_of(mesh and safe(function() return mesh:GetPostProcessInstance() end)))
                write("  num_materials=" .. tostring(n))
                for i = 0, n - 1 do write("  material[" .. i .. "]=" .. name_of(safe(function() return mesh:GetMaterial(i) end))) end
            end
        end
    end
end

LoopAsync(3000, function()
    ExecuteInGameThread(function()
        local ok, err = pcall(inspect)
        if not ok then write("inspect error: " .. tostring(err)) end
    end)
    return false
end)

ExecuteWithDelay(15000, function()
    ExecuteInGameThread(function()
        local ok, err = pcall(checkAssets)
        if not ok then write("asset check error: " .. tostring(err)) end
    end)
end)

local dumped = false
ExecuteWithDelay(20000, function()
    if dumped then return end
    dumped = true
    if DumpUSMAP then
        local ok, err = pcall(DumpUSMAP)
        write("DumpUSMAP " .. (ok and "requested" or ("failed: " .. tostring(err))))
    else
        write("DumpUSMAP not available in this UE4SS build")
    end
end)
