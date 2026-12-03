// SPDX-License-Identifier: MIT
using UnrealBuildTool;

public class DadmodEditor : ModuleRules
{
	public DadmodEditor(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		bUseUnity = false;
		PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine" });
		PrivateDependencyModuleNames.AddRange(new[] {
			"UnrealEd", "AnimGraph", "AnimGraphRuntime", "BlueprintGraph", "Kismet", "KismetCompiler", "AssetTools"
		});
	}
}
