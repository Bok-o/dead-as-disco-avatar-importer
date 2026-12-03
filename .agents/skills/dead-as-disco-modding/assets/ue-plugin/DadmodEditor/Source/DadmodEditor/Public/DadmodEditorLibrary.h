// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "DadmodEditorLibrary.generated.h"

class USkeletalMesh;

/** One simulated bone chain (root..tip must be a linear parent chain in the mesh). */
USTRUCT(BlueprintType)
struct FDadmodPhysicsChain
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FName RootBone;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FName TipBone;

	/** Symmetric swing limit per joint, degrees (widened per joint to the rest bend + 5 degrees). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float AngularLimitDeg = 20.f;

	/** Symmetric twist limit per joint around the bone's length axis, degrees. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float TwistLimitDeg = 10.f;

	/** Angular spring pulling the chain back to the animated pose (0 = off). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float Stiffness = 0.f;

	/** Bone whose sphere the chain must stay outside of (NAME_None = no collision). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FName CollisionBone;

	/** Sphere centre in component space (cm, reference pose). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FVector CollisionCenter = FVector::ZeroVector;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float CollisionRadius = 0.f;

	/** KawaiiPhysics: where the dummy tip points, in component space (cm, reference pose). Used when bHasDummyTarget;
	 *  otherwise the tip extends the chain's last segment. Single-bone (jiggle) chains need it. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	bool bHasDummyTarget = false;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FVector DummyTarget = FVector::ZeroVector;

	/** KawaiiPhysics: use the Kawaii* values below instead of the shared ones in FDadmodPhysicsSettings. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	bool bOverrideKawaii = false;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiDamping = 0.1f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiStiffness = 0.05f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiWorldDampingLocation = 0.5f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiWorldDampingRotation = 0.5f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiRadius = 2.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiLimitAngle = 20.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FVector KawaiiGravity = FVector::ZeroVector;
};

USTRUCT(BlueprintType)
struct FDadmodPhysicsSettings
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float GravityScale = 1.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float LinearDamping = 0.9f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float AngularDamping = 0.9f;

	/** Collision sphere radius of each simulated body, cm. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float BodyRadius = 1.5f;

	/** How strongly character acceleration drives the chains (component-space simulation). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float ComponentLinearAccScale = 0.3f;

	/** 0..1, how much actor rotation affects the simulation. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float SimSpaceAngularAlpha = 1.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float MaxAngularVelocity = 6.f;

	/** rad/s^2; limits fly-out on sudden turns (Epic suggests ~100 for characters). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float MaxAngularAcceleration = 100.f;

	/** cm/s^2 per axis; clamps the character acceleration fed to the chains (dashes, knockbacks, teleports). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float LinearAccClamp = 2000.f;

	/** "kawaii": KawaiiPhysics nodes (what the game's own characters use; needs the KawaiiPhysics plugin in the editor and
	 *  the same KawaiiPhysics version in the game). "animdynamics": engine AnimDynamics nodes. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FString Solver = TEXT("kawaii");

	/** KawaiiPhysics per-bone settings (defaults: the game's own hair setup on Charlie). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiDamping = 0.15f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiStiffness = 0.025f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiWorldDampingLocation = 0.4f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiWorldDampingRotation = 0.6f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiRadius = 4.f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float KawaiiLimitAngle = 15.f;
	/** cm/s^2, component space; the game's hair uses zero gravity and relies on stiffness. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	FVector KawaiiGravity = FVector::ZeroVector;

	/** Bones scaled to zero after the input pose (e.g. head_prop hides the glasses attachment). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	TArray<FName> HideBones;
};

/**
 * Automatic eye blink, driven from the AnimBlueprint's event graph. Either show one of three material sections at a time
 * (open / half closed / closed copies of the eyelid faces: ShowMaterialSection, called only when the state changes), or,
 * when no sections are given, SetMorphTarget on the owning mesh.
 */
USTRUCT(BlueprintType)
struct FDadmodBlinkSettings
{
	GENERATED_BODY()

	/** Morph targets set together (one that closes both eyes, or a left/right pair). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	TArray<FName> Morphs;

	/** One blink per interval; several intervals overlap into an irregular rhythm. Seconds of game time. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	TArray<float> IntervalsSeconds;

	/** How long the eyes are not fully open during one blink, seconds. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float DurationSeconds = 0.15f;

	/** Closing (and opening) time inside the duration, seconds; at most half the duration. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float RampSeconds = 0.04f;

	/** Morph weight with the eyes closed (morph mode); peak of the blink pulse. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	float Weight = 1.f;

	/** Material slot indices of the open, half-closed and closed eyelid copies (section mode). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	TArray<int32> SectionsOpen;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	TArray<int32> SectionsHalf;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	TArray<int32> SectionsClosed;

	/** LODs of the mesh; hidden sections are set per LOD. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Dadmod")
	int32 LodCount = 1;
};

UCLASS()
class DADMODEDITOR_API UDadmodEditorLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/**
	 * Create a post-process AnimBlueprint at AssetPath ("/Game/.../PABP_Name") for Mesh's skeleton:
	 * Input Pose -> [ModifyBone scale 0 per HideBones] -> [AnimDynamics per chain] -> Output.
	 * Only engine runtime node types are used, so the cooked asset needs no plugin at runtime.
	 * Returns an empty string on success, otherwise an error message. The asset is not saved.
	 */
	UFUNCTION(BlueprintCallable, Category = "Dadmod")
	static FString BuildPostProcessAnimBlueprint(const FString& AssetPath, USkeletalMesh* Mesh,
		const TArray<FDadmodPhysicsChain>& Chains, const FDadmodPhysicsSettings& Settings);

	/** The names in Bones that Mesh's reference skeleton lacks (all of them when Mesh is null). BuildPostProcessAnimBlueprint
	 * skips such HideBones; callers use this to report which bones really got a ModifyBone node. */
	UFUNCTION(BlueprintCallable, Category = "Dadmod")
	static TArray<FName> FindMissingBones(USkeletalMesh* Mesh, const TArray<FName>& Bones);

	/**
	 * Add an automatic blink to the AnimBlueprint at AssetPath (in memory or on disk). Event Blueprint Update Animation
	 * computes W, the largest of one trapezoid pulse per interval over game time. Section mode: state = (W >= 0.25) +
	 * (W >= 0.75), and when it differs from the member variable DadmodBlinkState, GetOwningComponent()->
	 * ShowMaterialSection shows that state's sections and hides the others. Morph mode: SetMorphTarget(Morph, W) for
	 * every morph. Only engine functions are called, so the cooked asset needs no plugin.
	 * Returns an empty string on success, otherwise an error message. The asset is compiled but not saved.
	 */
	UFUNCTION(BlueprintCallable, Category = "Dadmod")
	static FString AddBlinkDriver(const FString& AssetPath, const FDadmodBlinkSettings& Settings);

	/**
	 * Empty the skeletal meshes the game attaches to the character under the given component tags, every update while
	 * this AnimBlueprint runs. The game's cosmetic component spawns Charlie's hair (tag "Hair") as a separate component
	 * on the body mesh; a body swap leaves it in place, copying the new body's pose. Event Blueprint Update Animation ->
	 * GetOwningActor()->FindComponentByTag(SkeletalMeshComponent, Tag); when it exists and still has a mesh,
	 * SetSkeletalMeshAsset(None). The nodes run before whatever the event already drove (the blink driver).
	 * Returns an empty string on success, otherwise an error message. The asset is compiled but not saved.
	 */
	UFUNCTION(BlueprintCallable, Category = "Dadmod")
	static FString AddHideAttachedMeshes(const FString& AssetPath, const TArray<FName>& Tags);
};
