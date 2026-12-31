// SPDX-License-Identifier: MIT
#include "DadmodEditorLibrary.h"

#include "AnimGraphNode_AnimDynamics.h"
#include "AnimGraphNode_ComponentToLocalSpace.h"
#include "AnimGraphNode_LinkedInputPose.h"
#include "AnimGraphNode_LocalToComponentSpace.h"
#include "AnimGraphNode_ModifyBone.h"
#include "AnimGraphNode_Root.h"
#include "AnimationGraphSchema.h"
#include "Animation/AnimBlueprint.h"
#include "Animation/AnimInstance.h"
#include "AssetToolsModule.h"
#include "Components/SkeletalMeshComponent.h"
#include "K2Node_CallFunction.h"
#include "K2Node_Event.h"
#include "K2Node_IfThenElse.h"
#include "K2Node_VariableGet.h"
#include "K2Node_VariableSet.h"
#include "Kismet/KismetMathLibrary.h"
#include "Kismet/KismetSystemLibrary.h"
#include "Kismet2/CompilerResultsLog.h"
#include "Logging/TokenizedMessage.h"
#include "EdGraph/EdGraph.h"
#include "EdGraphSchema_K2.h"
#include "Engine/SkeletalMesh.h"
#include "GameFramework/Actor.h"
#include "Factories/AnimBlueprintFactory.h"
#include "IAssetTools.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DadmodEditor)

namespace
{
	UEdGraphPin* FindPosePin(UEdGraphNode* Node, EEdGraphPinDirection Dir)
	{
		for (UEdGraphPin* Pin : Node->Pins)
		{
			if (Pin && Pin->Direction == Dir && UAnimationGraphSchema::IsPosePin(Pin->PinType))
			{
				return Pin;
			}
		}
		return nullptr;
	}

	bool Link(const UEdGraphSchema* Schema, UEdGraphNode* From, UEdGraphNode* To, FString& Err)
	{
		UEdGraphPin* Out = FindPosePin(From, EGPD_Output);
		UEdGraphPin* In = FindPosePin(To, EGPD_Input);
		if (!Out || !In || !Schema->TryCreateConnection(Out, In))
		{
			Err = FString::Printf(TEXT("could not link %s -> %s"), *From->GetName(), *To->GetName());
			return false;
		}
		return true;
	}

	UEdGraphNode* CreateNodeOfClass(UEdGraph& Graph, UClass* Cls)
	{
		UEdGraphNode* N = NewObject<UEdGraphNode>(&Graph, Cls, NAME_None, RF_Transactional);
		Graph.AddNode(N, false, false);
		N->CreateNewGuid();
		N->PostPlacedNewNode();
		N->AllocateDefaultPins();
		return N;
	}

	/** Set a property of an anim graph node's runtime struct ("Node") from its text form. */
	bool SetNodeValue(UEdGraphNode* N, const TCHAR* Name, const FString& Text, FString& Err)
	{
		FStructProperty* NodeProp = FindFProperty<FStructProperty>(N->GetClass(), TEXT("Node"));
		FProperty* P = NodeProp ? NodeProp->Struct->FindPropertyByName(FName(Name)) : nullptr;
		if (!P)
		{
			Err = FString::Printf(TEXT("%s: no property %s"), *N->GetClass()->GetName(), Name);
			return false;
		}
		void* NodePtr = NodeProp->ContainerPtrToValuePtr<void>(N);
		if (!P->ImportText_Direct(*Text, P->ContainerPtrToValuePtr<void>(NodePtr), nullptr, PPF_None))
		{
			Err = FString::Printf(TEXT("%s: cannot parse %s = %s"), *N->GetClass()->GetName(), Name, *Text);
			return false;
		}
		return true;
	}

	FString Vec(const FVector& V) { return FString::Printf(TEXT("(X=%f,Y=%f,Z=%f)"), V.X, V.Y, V.Z); }

	FTransform ComponentSpace(const FReferenceSkeleton& Ref, int32 Index)
	{
		FTransform T = Ref.GetRefBonePose()[Index];
		for (int32 P = Ref.GetParentIndex(Index); P != INDEX_NONE; P = Ref.GetParentIndex(P))
		{
			T = T * Ref.GetRefBonePose()[P];
		}
		return T;
	}
}

FString UDadmodEditorLibrary::BuildPostProcessAnimBlueprint(const FString& AssetPath, USkeletalMesh* Mesh,
	const TArray<FDadmodPhysicsChain>& Chains, const FDadmodPhysicsSettings& S)
{
	if (!Mesh || !Mesh->GetSkeleton())
	{
		return TEXT("mesh or skeleton missing");
	}
	FString PackagePath, AssetName;
	if (!AssetPath.Split(TEXT("/"), &PackagePath, &AssetName, ESearchCase::CaseSensitive, ESearchDir::FromEnd))
	{
		return TEXT("bad asset path");
	}
	const FReferenceSkeleton& Ref = Mesh->GetRefSkeleton();

	UAnimBlueprintFactory* Factory = NewObject<UAnimBlueprintFactory>();
	Factory->TargetSkeleton = Mesh->GetSkeleton();
	Factory->ParentClass = UAnimInstance::StaticClass();
	Factory->BlueprintType = BPTYPE_Normal;
	Factory->PreviewSkeletalMesh = Mesh;
	IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
	UAnimBlueprint* BP = Cast<UAnimBlueprint>(AssetTools.CreateAsset(AssetName, PackagePath, UAnimBlueprint::StaticClass(), Factory));
	if (!BP)
	{
		return TEXT("could not create AnimBlueprint (does the asset already exist?)");
	}

	UEdGraph* Graph = nullptr;
	for (UEdGraph* G : BP->FunctionGraphs)
	{
		if (G && G->GetFName() == UEdGraphSchema_K2::GN_AnimGraph)
		{
			Graph = G;
		}
	}
	if (!Graph)
	{
		return TEXT("AnimGraph not found");
	}
	UAnimGraphNode_Root* Root = nullptr;
	for (UEdGraphNode* N : Graph->Nodes)
	{
		if (UAnimGraphNode_Root* R = Cast<UAnimGraphNode_Root>(N))
		{
			Root = R;
		}
	}
	if (!Root)
	{
		return TEXT("output pose node not found");
	}
	const UEdGraphSchema* Schema = Graph->GetSchema();
	FString Err;
	int32 X = -400 * (3 + S.HideBones.Num() + Chains.Num());
	auto Place = [&X](UEdGraphNode* N) { N->NodePosX = X; N->NodePosY = 0; X += 400; };

	FGraphNodeCreator<UAnimGraphNode_LinkedInputPose> InCreator(*Graph);
	UAnimGraphNode_LinkedInputPose* InPose = InCreator.CreateNode();
	Place(InPose);
	InCreator.Finalize();

	FGraphNodeCreator<UAnimGraphNode_LocalToComponentSpace> L2CCreator(*Graph);
	UAnimGraphNode_LocalToComponentSpace* L2C = L2CCreator.CreateNode();
	Place(L2C);
	L2CCreator.Finalize();
	if (!Link(Schema, InPose, L2C, Err)) return Err;
	UEdGraphNode* Prev = L2C;

	for (const FName& Bone : S.HideBones)
	{
		if (Ref.FindBoneIndex(Bone) == INDEX_NONE)
		{
			continue; // not an error (the default glasses bone is absent from most avatars); FindMissingBones reports it
		}
		FGraphNodeCreator<UAnimGraphNode_ModifyBone> C(*Graph);
		UAnimGraphNode_ModifyBone* N = C.CreateNode();
		N->Node.BoneToModify.BoneName = Bone;
		N->Node.TranslationMode = BMM_Ignore;
		N->Node.RotationMode = BMM_Ignore;
		N->Node.ScaleMode = BMM_Replace;
		N->Node.ScaleSpace = BCS_BoneSpace;
		N->Node.Scale = FVector::ZeroVector;
		Place(N);
		C.Finalize();
		if (UEdGraphPin* ScalePin = N->FindPin(TEXT("Scale")))
		{
			Schema->TrySetDefaultValue(*ScalePin, TEXT("0.000000,0.000000,0.000000"));
		}
		if (!Link(Schema, Prev, N, Err)) return Err;
		Prev = N;
	}

	const bool bKawaii = S.Solver.Equals(TEXT("kawaii"), ESearchCase::IgnoreCase);
	UClass* KawaiiNodeClass = bKawaii ? FindObject<UClass>(nullptr, TEXT("/Script/KawaiiPhysicsEd.AnimGraphNode_KawaiiPhysics")) : nullptr;
	if (bKawaii && !KawaiiNodeClass)
	{
		return TEXT("KawaiiPhysics editor module not loaded (enable the KawaiiPhysics plugin in the authoring project)");
	}

	for (const FDadmodPhysicsChain& Chain : Chains)
	{
		const int32 RootIdx = Ref.FindBoneIndex(Chain.RootBone);
		const int32 TipIdx = Ref.FindBoneIndex(Chain.TipBone);
		if (RootIdx == INDEX_NONE || TipIdx == INDEX_NONE)
		{
			return FString::Printf(TEXT("chain %s..%s: bone not in mesh"), *Chain.RootBone.ToString(), *Chain.TipBone.ToString());
		}
		TArray<int32> Bones;
		for (int32 B = TipIdx; B != INDEX_NONE; B = Ref.GetParentIndex(B))
		{
			Bones.Insert(B, 0);
			if (B == RootIdx) break;
		}
		if (Bones[0] != RootIdx)
		{
			return FString::Printf(TEXT("chain %s..%s: tip is not a descendant of root"), *Chain.RootBone.ToString(), *Chain.TipBone.ToString());
		}

		if (bKawaii)
		{
			UEdGraphNode* N = CreateNodeOfClass(*Graph, KawaiiNodeClass);
			// forward axis + dummy tip length from the chain's last segment (bones of a mapped chain share one length axis),
			// or from an explicit dummy target (single-bone jiggle chains), snapped to the nearest axis of the tip bone
			const FVector TipLocal = Chain.bHasDummyTarget
				? ComponentSpace(Ref, Bones.Last()).InverseTransformPosition(Chain.DummyTarget)
				: (Bones.Num() > 1 ? Ref.GetRefBonePose()[Bones.Last()].GetLocation() : FVector(5.f, 0.f, 0.f));
			const FVector A = TipLocal.GetAbs();
			const int32 Axis = (A.X >= A.Y && A.X >= A.Z) ? 0 : (A.Y >= A.Z ? 1 : 2);
			static const TCHAR* AxisNames[3][2] = {{TEXT("X_Positive"), TEXT("X_Negative")}, {TEXT("Y_Positive"), TEXT("Y_Negative")}, {TEXT("Z_Positive"), TEXT("Z_Negative")}};
			const TCHAR* AxisName = AxisNames[Axis][TipLocal[Axis] >= 0.f ? 0 : 1];
			const float Dummy = FMath::Max(3.f, TipLocal.Size());
			const bool bOv = Chain.bOverrideKawaii;
			bool bOk = SetNodeValue(N, TEXT("RootBone"), FString::Printf(TEXT("(BoneName=\"%s\")"), *Chain.RootBone.ToString()), Err)
				&& SetNodeValue(N, TEXT("DummyBoneLength"), FString::SanitizeFloat(Dummy), Err)
				&& SetNodeValue(N, TEXT("BoneForwardAxis"), AxisName, Err)
				&& SetNodeValue(N, TEXT("PhysicsSettings"), FString::Printf(TEXT("(Damping=%f,Stiffness=%f,WorldDampingLocation=%f,WorldDampingRotation=%f,Radius=%f,LimitAngle=%f)"),
					bOv ? Chain.KawaiiDamping : S.KawaiiDamping, bOv ? Chain.KawaiiStiffness : S.KawaiiStiffness,
					bOv ? Chain.KawaiiWorldDampingLocation : S.KawaiiWorldDampingLocation, bOv ? Chain.KawaiiWorldDampingRotation : S.KawaiiWorldDampingRotation,
					bOv ? Chain.KawaiiRadius : S.KawaiiRadius, bOv ? Chain.KawaiiLimitAngle : S.KawaiiLimitAngle), Err)
				&& SetNodeValue(N, TEXT("Gravity"), Vec(bOv ? Chain.KawaiiGravity : S.KawaiiGravity), Err);
			if (!bOk) return Err;
			// head sphere, shrunk so no simulated bone starts inside it
			if (!Chain.CollisionBone.IsNone() && Chain.CollisionRadius > 0.f && Ref.FindBoneIndex(Chain.CollisionBone) != INDEX_NONE)
			{
				float R = Chain.CollisionRadius;
				for (int32 B : Bones)
				{
					R = FMath::Min(R, (float)FVector::Dist(ComponentSpace(Ref, B).GetLocation(), Chain.CollisionCenter) - S.KawaiiRadius - 0.5f);
				}
				if (R >= 3.f)
				{
					const FVector Off = ComponentSpace(Ref, Ref.FindBoneIndex(Chain.CollisionBone)).InverseTransformPosition(Chain.CollisionCenter);
					if (!SetNodeValue(N, TEXT("SphericalLimits"), FString::Printf(TEXT("((DrivingBone=(BoneName=\"%s\"),OffsetLocation=%s,Radius=%f,LimitType=Outer))"),
						*Chain.CollisionBone.ToString(), *Vec(Off), R), Err)) return Err;
				}
			}
			Place(N);
			if (!Link(Schema, Prev, N, Err)) return Err;
			Prev = N;
			continue;
		}

		FGraphNodeCreator<UAnimGraphNode_AnimDynamics> C(*Graph);
		UAnimGraphNode_AnimDynamics* N = C.CreateNode();
		FAnimNode_AnimDynamics& D = N->Node;
		D.BoundBone.BoneName = Chain.RootBone;
		D.bChain = Bones.Num() > 1;
		D.ChainEnd.BoneName = Chain.TipBone;
		D.SimulationSpace = AnimPhysSimSpaceType::Component;
		D.GravityScale = S.GravityScale;
		D.bOverrideLinearDamping = true;
		D.LinearDampingOverride = S.LinearDamping;
		D.bOverrideAngularDamping = true;
		D.AngularDampingOverride = S.AngularDamping;
		D.bAngularSpring = Chain.Stiffness > 0.f;
		D.AngularSpringConstant = Chain.Stiffness;
		D.ComponentLinearAccScale = FVector(S.ComponentLinearAccScale);
		D.ComponentAppliedLinearAccClamp = FVector(S.LinearAccClamp);
		D.SimSpaceSettings.SimSpaceAngularAlpha = S.SimSpaceAngularAlpha;
		D.SimSpaceSettings.MaxAngularVelocity = S.MaxAngularVelocity;
		D.SimSpaceSettings.MaxAngularAcceleration = S.MaxAngularAcceleration;
		D.bEnableWind = false;

		// Collision sphere: a body that starts inside an outer limit is shoved out violently, so the radius is shrunk
		// until every body of this chain (and its collision sphere) starts clear of it.
		float CollRadius = 0.f;
		if (!Chain.CollisionBone.IsNone() && Chain.CollisionRadius > 0.f && Ref.FindBoneIndex(Chain.CollisionBone) != INDEX_NONE)
		{
			CollRadius = Chain.CollisionRadius;
			const float BodyR = FMath::Max(1.f, S.BodyRadius);
			for (int32 i = 0; i < Bones.Num(); ++i)
			{
				const FVector P0 = ComponentSpace(Ref, Bones[i]).GetLocation();
				const FVector P1 = (i + 1 < Bones.Num()) ? ComponentSpace(Ref, Bones[i + 1]).GetLocation() : P0;
				const float Dist = FVector::Dist((P0 + P1) * 0.5f, Chain.CollisionCenter);
				CollRadius = FMath::Min(CollRadius, Dist - BodyR - 0.5f);
			}
		}
		const bool bCollide = CollRadius >= 3.f;
		if (bCollide)
		{
			const FTransform CollCS = ComponentSpace(Ref, Ref.FindBoneIndex(Chain.CollisionBone));
			FAnimPhysSphericalLimit Limit;
			Limit.DrivingBone.BoneName = Chain.CollisionBone;
			Limit.SphereLocalOffset = CollCS.InverseTransformPosition(Chain.CollisionCenter);
			Limit.LimitRadius = CollRadius;
			Limit.LimitType = ESphericalLimitType::Outer;
			D.SphericalLimits.Add(Limit);
			D.bUseSphericalLimits = true;
		}
		D.bUsePlanarLimit = false;

		D.PhysicsBodyDefinitions.Reset();
		FVector LastSegLocal = FVector(5.f, 0.f, 0.f);
		for (int32 i = 0; i < Bones.Num(); ++i)
		{
			const FTransform BoneCS = ComponentSpace(Ref, Bones[i]);
			FVector SegLocal = LastSegLocal;
			if (i + 1 < Bones.Num())
			{
				SegLocal = BoneCS.InverseTransformPosition(ComponentSpace(Ref, Bones[i + 1]).GetLocation());
			}
			else if (i > 0)
			{
				// tip: continue the previous segment's direction and length
				const FTransform ParentCS = ComponentSpace(Ref, Bones[i - 1]);
				SegLocal = BoneCS.InverseTransformVector(BoneCS.GetLocation() - ParentCS.GetLocation());
			}
			if (SegLocal.Size() < 0.5f)
			{
				SegLocal = SegLocal.GetSafeNormal(UE_SMALL_NUMBER, FVector::XAxisVector) * 0.5f;
			}
			LastSegLocal = SegLocal;
			FAnimPhysBodyDefinition Def;
			Def.BoundBone.BoneName = Ref.GetBoneName(Bones[i]);
			const float Half = FMath::Max(0.5f, SegLocal.Size() * 0.5f);
			Def.BoxExtents = FVector(Half, Half, Half);
			Def.LocalJointOffset = SegLocal * 0.5f;
			// Joint limits are measured on the rotation relative to the previous body (identity frame), so the rest
			// bend of this joint must fit inside them; twist is about the bone's length axis.
			const FVector A = SegLocal.GetAbs();
			const int32 Axis = (A.X >= A.Y && A.X >= A.Z) ? 0 : (A.Y >= A.Z ? 1 : 2);
			const float RestBendDeg = (i > 0) ? FMath::RadiansToDegrees(Ref.GetRefBonePose()[Bones[i]].GetRotation().GetAngle()) : 0.f;
			const float Swing = FMath::Clamp(FMath::Max(Chain.AngularLimitDeg, RestBendDeg + 5.f), 1.f, 80.f);
			const float Twist = FMath::Clamp(FMath::Max(Chain.TwistLimitDeg, (Axis == 0 ? 0.f : RestBendDeg) + 5.f), 1.f, 80.f);
			FVector Lim(Swing);
			Lim[Axis] = Twist;
			Def.ConstraintSetup.AngularConstraintType = AnimPhysAngularConstraintType::Angular;
			Def.ConstraintSetup.TwistAxis = Axis == 0 ? AnimPhysTwistAxis::AxisX : (Axis == 1 ? AnimPhysTwistAxis::AxisY : AnimPhysTwistAxis::AxisZ);
			Def.ConstraintSetup.AngularLimitsMin = -Lim;
			Def.ConstraintSetup.AngularLimitsMax = Lim;
			Def.CollisionType = bCollide ? AnimPhysCollisionType::CustomSphere : AnimPhysCollisionType::CoM;
			Def.SphereCollisionRadius = FMath::Max(1.f, S.BodyRadius);
			D.PhysicsBodyDefinitions.Add(Def);
		}

		Place(N);
		C.Finalize();
		if (!Link(Schema, Prev, N, Err)) return Err;
		Prev = N;
	}

	FGraphNodeCreator<UAnimGraphNode_ComponentToLocalSpace> C2LCreator(*Graph);
	UAnimGraphNode_ComponentToLocalSpace* C2L = C2LCreator.CreateNode();
	Place(C2L);
	C2LCreator.Finalize();
	if (!Link(Schema, Prev, C2L, Err)) return Err;
	if (!Link(Schema, C2L, Root, Err)) return Err;

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(BP);
	FKismetEditorUtilities::CompileBlueprint(BP);
	if (BP->Status == BS_Error)
	{
		return TEXT("AnimBlueprint failed to compile");
	}
	return FString();
}

TArray<FName> UDadmodEditorLibrary::FindMissingBones(USkeletalMesh* Mesh, const TArray<FName>& Bones)
{
	TArray<FName> Missing;
	for (const FName& Bone : Bones)
	{
		if (!Mesh || Mesh->GetRefSkeleton().FindBoneIndex(Bone) == INDEX_NONE)
		{
			Missing.Add(Bone);
		}
	}
	return Missing;
}

namespace
{
	UK2Node_CallFunction* AddCall(UEdGraph& Graph, UClass* Cls, const TCHAR* Fn, int32 X, int32 Y, FString& Err)
	{
		UFunction* F = Cls->FindFunctionByName(FName(Fn));
		if (!F)
		{
			Err = FString::Printf(TEXT("function %s::%s not found"), *Cls->GetName(), Fn);
			return nullptr;
		}
		FGraphNodeCreator<UK2Node_CallFunction> C(Graph);
		UK2Node_CallFunction* N = C.CreateNode();
		N->SetFromFunction(F);
		N->NodePosX = X;
		N->NodePosY = Y;
		C.Finalize();
		return N;
	}

	bool Wire(const UEdGraphSchema* Schema, UEdGraphNode* From, FName FromPin, UEdGraphNode* To, FName ToPin, FString& Err)
	{
		UEdGraphPin* A = From ? From->FindPin(FromPin, EGPD_Output) : nullptr;
		UEdGraphPin* B = To ? To->FindPin(ToPin, EGPD_Input) : nullptr;
		if (!A || !B || !Schema->TryCreateConnection(A, B))
		{
			Err = FString::Printf(TEXT("could not wire %s.%s -> %s.%s"), From ? *From->GetName() : TEXT("?"), *FromPin.ToString(),
				To ? *To->GetName() : TEXT("?"), *ToPin.ToString());
			return false;
		}
		return true;
	}

	bool SetPinDefault(const UEdGraphSchema* Schema, UEdGraphNode* N, FName Pin, const FString& Value, FString& Err)
	{
		UEdGraphPin* P = N ? N->FindPin(Pin, EGPD_Input) : nullptr;
		if (!P)
		{
			Err = FString::Printf(TEXT("pin %s not found on %s"), *Pin.ToString(), N ? *N->GetName() : TEXT("?"));
			return false;
		}
		Schema->TrySetDefaultValue(*P, Value);
		return true;
	}
}

FString UDadmodEditorLibrary::AddBlinkDriver(const FString& AssetPath, const FDadmodBlinkSettings& S)
{
	const bool bSections = S.SectionsOpen.Num() > 0 || S.SectionsHalf.Num() > 0 || S.SectionsClosed.Num() > 0;
	if (bSections && (S.SectionsOpen.Num() == 0 || S.SectionsHalf.Num() == 0 || S.SectionsClosed.Num() == 0))
	{
		return TEXT("blink: section mode needs open, half and closed sections");
	}
	if ((!bSections && S.Morphs.Num() == 0) || S.IntervalsSeconds.Num() == 0)
	{
		return TEXT("blink: no morphs or sections, or no intervals");
	}
	if (S.DurationSeconds <= 0.f || S.RampSeconds <= 0.f || S.RampSeconds > S.DurationSeconds * 0.5f)
	{
		return TEXT("blink: need 0 < RampSeconds <= DurationSeconds / 2");
	}
	FString PackagePath, AssetName;
	if (!AssetPath.Split(TEXT("/"), &PackagePath, &AssetName, ESearchCase::CaseSensitive, ESearchDir::FromEnd))
	{
		return TEXT("bad asset path");
	}
	UAnimBlueprint* BP = LoadObject<UAnimBlueprint>(nullptr, *(AssetPath + TEXT(".") + AssetName));
	if (!BP)
	{
		return FString::Printf(TEXT("AnimBlueprint %s not found"), *AssetPath);
	}
	UEdGraph* Graph = FBlueprintEditorUtils::FindEventGraph(BP);
	if (!Graph)
	{
		return TEXT("event graph not found");
	}
	const UEdGraphSchema* Schema = Graph->GetSchema();
	FString Err;

	const FName UpdateName(TEXT("BlueprintUpdateAnimation"));
	UK2Node_Event* Ev = FBlueprintEditorUtils::FindOverrideForFunction(BP, UAnimInstance::StaticClass(), UpdateName);
	if (!Ev)
	{
		int32 PosY = 0;
		Ev = FKismetEditorUtilities::AddDefaultEventNode(BP, Graph, UpdateName, UAnimInstance::StaticClass(), PosY);
	}
	if (!Ev)
	{
		return TEXT("could not create the Blueprint Update Animation event");
	}
	// the factory places the event as a disabled "ghost" node, which never runs
	Ev->SetEnabledState(ENodeEnabledState::Enabled, false);
	Ev->NodeComment.Empty();
	Ev->bCommentBubbleVisible = false;
	Ev->bCommentBubblePinned = false;
	const int32 X0 = Ev->NodePosX, Y0 = Ev->NodePosY;
	// section mode keeps the last shown state in a member variable; add it before any node is placed, because adding a
	// variable regenerates the skeleton class
	const FName VarName(TEXT("DadmodBlinkState"));
	if (bSections && FBlueprintEditorUtils::FindNewVariableIndex(BP, VarName) == INDEX_NONE)
	{
		FEdGraphPinType IntType;
		IntType.PinCategory = UEdGraphSchema_K2::PC_Int;
		if (!FBlueprintEditorUtils::AddMemberVariable(BP, VarName, IntType, TEXT("-1")))
		{
			return TEXT("blink: could not add the state variable");
		}
	}

	// per interval I: w = clamp((D/2 - |(t mod I) - D|) * W/R, 0, W), i.e. R seconds closing, D - 2R closed, R opening
	UClass* Math = UKismetMathLibrary::StaticClass();
	UK2Node_CallFunction* Time = AddCall(*Graph, UKismetSystemLibrary::StaticClass(), TEXT("GetGameTimeInSeconds"), X0, Y0 + 300, Err);
	if (!Time)
	{
		return Err;
	}
	const double D = S.DurationSeconds, R = S.RampSeconds, W = S.Weight;
	const FName RV = UEdGraphSchema_K2::PN_ReturnValue;
	UEdGraphNode* Combined = nullptr;
	int32 Row = 0;
	for (const float Interval : S.IntervalsSeconds)
	{
		if (Interval < 2.f * S.DurationSeconds)
		{
			return TEXT("blink: every interval must be at least twice the duration");
		}
		const int32 Y = Y0 + 300 + 220 * Row++;
		int32 X = X0 + 300;
		auto Next = [&X]() { X += 260; return X; };
		UK2Node_CallFunction* Mod = AddCall(*Graph, Math, TEXT("Percent_FloatFloat"), Next(), Y, Err);
		UK2Node_CallFunction* Off = Mod ? AddCall(*Graph, Math, TEXT("Subtract_DoubleDouble"), Next(), Y, Err) : nullptr;
		UK2Node_CallFunction* Abs = Off ? AddCall(*Graph, Math, TEXT("Abs"), Next(), Y, Err) : nullptr;
		UK2Node_CallFunction* Half = Abs ? AddCall(*Graph, Math, TEXT("Subtract_DoubleDouble"), Next(), Y, Err) : nullptr;
		UK2Node_CallFunction* Gain = Half ? AddCall(*Graph, Math, TEXT("Multiply_DoubleDouble"), Next(), Y, Err) : nullptr;
		UK2Node_CallFunction* Clamp = Gain ? AddCall(*Graph, Math, TEXT("FClamp"), Next(), Y, Err) : nullptr;
		if (!Clamp
			|| !Wire(Schema, Time, RV, Mod, TEXT("A"), Err)
			|| !SetPinDefault(Schema, Mod, TEXT("B"), FString::SanitizeFloat(Interval), Err)
			|| !Wire(Schema, Mod, RV, Off, TEXT("A"), Err)
			|| !SetPinDefault(Schema, Off, TEXT("B"), FString::SanitizeFloat(D), Err)
			|| !Wire(Schema, Off, RV, Abs, TEXT("A"), Err)
			|| !SetPinDefault(Schema, Half, TEXT("A"), FString::SanitizeFloat(D * 0.5), Err)
			|| !Wire(Schema, Abs, RV, Half, TEXT("B"), Err)
			|| !Wire(Schema, Half, RV, Gain, TEXT("A"), Err)
			|| !SetPinDefault(Schema, Gain, TEXT("B"), FString::SanitizeFloat(W / R), Err)
			|| !Wire(Schema, Gain, RV, Clamp, TEXT("Value"), Err)
			|| !SetPinDefault(Schema, Clamp, TEXT("Min"), TEXT("0.0"), Err)
			|| !SetPinDefault(Schema, Clamp, TEXT("Max"), FString::SanitizeFloat(W), Err))
		{
			return Err;
		}
		if (!Combined)
		{
			Combined = Clamp;
			continue;
		}
		UK2Node_CallFunction* Max = AddCall(*Graph, Math, TEXT("FMax"), Next(), Y, Err);
		if (!Max || !Wire(Schema, Combined, RV, Max, TEXT("A"), Err) || !Wire(Schema, Clamp, RV, Max, TEXT("B"), Err))
		{
			return Err;
		}
		Combined = Max;
	}

	UK2Node_CallFunction* Owner = AddCall(*Graph, UAnimInstance::StaticClass(), TEXT("GetOwningComponent"), X0 + 300, Y0 - 220, Err);
	if (!Owner)
	{
		return Err;
	}
	UEdGraphNode* PrevExec = Ev;
	if (Owner->GetExecPin())
	{
		// impure in this engine build: run it before the morph calls
		if (!Wire(Schema, PrevExec, UEdGraphSchema_K2::PN_Then, Owner, UEdGraphSchema_K2::PN_Execute, Err))
		{
			return Err;
		}
		PrevExec = Owner;
	}
	int32 X = X0 + 300 + 260 * 8;
	if (bSections)
	{
		// state = (w >= 0.25) + (w >= 0.75): 0 open, 1 half, 2 closed. ShowMaterialSection marks the render state dirty,
		// so it runs only when the state changes; the state variable starts at -1 so the first update hides the copies.
		const int32 YS = Y0 - 440;
		UK2Node_CallFunction* Ge1 = AddCall(*Graph, Math, TEXT("GreaterEqual_DoubleDouble"), X, YS, Err);
		UK2Node_CallFunction* Ge2 = Ge1 ? AddCall(*Graph, Math, TEXT("GreaterEqual_DoubleDouble"), X, YS + 160, Err) : nullptr;
		UK2Node_CallFunction* I1 = Ge2 ? AddCall(*Graph, Math, TEXT("Conv_BoolToInt"), X + 260, YS, Err) : nullptr;
		UK2Node_CallFunction* I2 = I1 ? AddCall(*Graph, Math, TEXT("Conv_BoolToInt"), X + 260, YS + 160, Err) : nullptr;
		UK2Node_CallFunction* Sum = I2 ? AddCall(*Graph, Math, TEXT("Add_IntInt"), X + 520, YS + 80, Err) : nullptr;
		UK2Node_CallFunction* Neq = Sum ? AddCall(*Graph, Math, TEXT("NotEqual_IntInt"), X + 780, YS + 80, Err) : nullptr;
		if (!Neq
			|| !Wire(Schema, Combined, RV, Ge1, TEXT("A"), Err) || !SetPinDefault(Schema, Ge1, TEXT("B"), TEXT("0.25"), Err)
			|| !Wire(Schema, Combined, RV, Ge2, TEXT("A"), Err) || !SetPinDefault(Schema, Ge2, TEXT("B"), TEXT("0.75"), Err)
			|| !Wire(Schema, Ge1, RV, I1, TEXT("InBool"), Err) || !Wire(Schema, Ge2, RV, I2, TEXT("InBool"), Err)
			|| !Wire(Schema, I1, RV, Sum, TEXT("A"), Err) || !Wire(Schema, I2, RV, Sum, TEXT("B"), Err)
			|| !Wire(Schema, Sum, RV, Neq, TEXT("A"), Err))
		{
			return Err;
		}
		FGraphNodeCreator<UK2Node_VariableGet> GetC(*Graph);
		UK2Node_VariableGet* Get = GetC.CreateNode();
		Get->VariableReference.SetSelfMember(VarName);
		Get->NodePosX = X + 520;
		Get->NodePosY = YS + 260;
		GetC.Finalize();
		if (!Wire(Schema, Get, VarName, Neq, TEXT("B"), Err))
		{
			return Err;
		}
		FGraphNodeCreator<UK2Node_IfThenElse> BrC(*Graph);
		UK2Node_IfThenElse* Br = BrC.CreateNode();
		Br->NodePosX = X + 1040;
		Br->NodePosY = Y0;
		BrC.Finalize();
		FGraphNodeCreator<UK2Node_VariableSet> SetC(*Graph);
		UK2Node_VariableSet* SetVar = SetC.CreateNode();
		SetVar->VariableReference.SetSelfMember(VarName);
		SetVar->NodePosX = X + 1300;
		SetVar->NodePosY = Y0;
		SetC.Finalize();
		if (!Wire(Schema, Neq, RV, Br, UEdGraphSchema_K2::PN_Condition, Err)
			|| !Wire(Schema, PrevExec, UEdGraphSchema_K2::PN_Then, Br, UEdGraphSchema_K2::PN_Execute, Err)
			|| !Wire(Schema, Sum, RV, SetVar, VarName, Err))
		{
			return Err;
		}
		// First update (state still -1): clear every hidden section first. The component keeps hidden-section flags per
		// LOD across mesh swaps when the LOD count stays the same (USkinnedMeshComponent::InitLODInfos)
		// (read for 5.7; re-check for 5.8). A previous mesh's flags would otherwise hide this mesh's slots of the same index.
		UK2Node_CallFunction* First = AddCall(*Graph, Math, TEXT("EqualEqual_IntInt"), X + 780, YS + 260, Err);
		if (!First || !Wire(Schema, Get, VarName, First, TEXT("A"), Err) || !SetPinDefault(Schema, First, TEXT("B"), TEXT("-1"), Err))
		{
			return Err;
		}
		FGraphNodeCreator<UK2Node_IfThenElse> FirstC(*Graph);
		UK2Node_IfThenElse* FirstBr = FirstC.CreateNode();
		FirstBr->NodePosX = X + 1040;
		FirstBr->NodePosY = Y0 + 200;
		FirstC.Finalize();
		if (!Wire(Schema, First, RV, FirstBr, UEdGraphSchema_K2::PN_Condition, Err)
			|| !Wire(Schema, Br, UEdGraphSchema_K2::PN_Then, FirstBr, UEdGraphSchema_K2::PN_Execute, Err)
			|| !Wire(Schema, FirstBr, UEdGraphSchema_K2::PN_Else, SetVar, UEdGraphSchema_K2::PN_Execute, Err))
		{
			return Err;
		}
		UEdGraphNode* ResetExec = FirstBr;
		FName ResetPin = UEdGraphSchema_K2::PN_Then;
		for (int32 Lod = 0; Lod < FMath::Max(1, S.LodCount); ++Lod)
		{
			UK2Node_CallFunction* ShowAll = AddCall(*Graph, USkinnedMeshComponent::StaticClass(), TEXT("ShowAllMaterialSections"),
				X + 1040 + 300 * (Lod + 1), Y0 + 200, Err);
			if (!ShowAll
				|| !Wire(Schema, ResetExec, ResetPin, ShowAll, UEdGraphSchema_K2::PN_Execute, Err)
				|| !Wire(Schema, Owner, RV, ShowAll, UEdGraphSchema_K2::PN_Self, Err)
				|| !SetPinDefault(Schema, ShowAll, TEXT("LODIndex"), FString::FromInt(Lod), Err))
			{
				return Err;
			}
			ResetExec = ShowAll;
			ResetPin = UEdGraphSchema_K2::PN_Then;
		}
		if (!Wire(Schema, ResetExec, ResetPin, SetVar, UEdGraphSchema_K2::PN_Execute, Err))
		{
			return Err;
		}
		PrevExec = SetVar;
		X += 1600;
		const TArray<int32>* Groups[3] = {&S.SectionsOpen, &S.SectionsHalf, &S.SectionsClosed};
		for (int32 State = 0; State < 3; ++State)
		{
			UK2Node_CallFunction* Eq = AddCall(*Graph, Math, TEXT("EqualEqual_IntInt"), X, Y0 + 300 + 160 * State, Err);
			if (!Eq || !Wire(Schema, Sum, RV, Eq, TEXT("A"), Err) || !SetPinDefault(Schema, Eq, TEXT("B"), FString::FromInt(State), Err))
			{
				return Err;
			}
			for (const int32 Slot : *Groups[State])
			{
				for (int32 Lod = 0; Lod < FMath::Max(1, S.LodCount); ++Lod)
				{
					UK2Node_CallFunction* Show = AddCall(*Graph, USkinnedMeshComponent::StaticClass(), TEXT("ShowMaterialSection"), X, Y0, Err);
					X += 380;
					if (!Show
						|| !Wire(Schema, PrevExec, UEdGraphSchema_K2::PN_Then, Show, UEdGraphSchema_K2::PN_Execute, Err)
						|| !Wire(Schema, Owner, RV, Show, UEdGraphSchema_K2::PN_Self, Err)
						|| !SetPinDefault(Schema, Show, TEXT("MaterialID"), FString::FromInt(Slot), Err)
						|| !SetPinDefault(Schema, Show, TEXT("SectionIndex"), TEXT("-1"), Err)
						|| !Wire(Schema, Eq, RV, Show, TEXT("bShow"), Err)
						|| !SetPinDefault(Schema, Show, TEXT("LODIndex"), FString::FromInt(Lod), Err))
					{
						return Err;
					}
					PrevExec = Show;
				}
			}
		}
	}
	for (const FName& Morph : (bSections ? TArray<FName>() : S.Morphs))
	{
		UK2Node_CallFunction* Set = AddCall(*Graph, USkeletalMeshComponent::StaticClass(), TEXT("SetMorphTarget"), X, Y0, Err);
		X += 380;
		if (!Set
			|| !Wire(Schema, PrevExec, UEdGraphSchema_K2::PN_Then, Set, UEdGraphSchema_K2::PN_Execute, Err)
			|| !Wire(Schema, Owner, RV, Set, UEdGraphSchema_K2::PN_Self, Err)
			|| !SetPinDefault(Schema, Set, TEXT("MorphTargetName"), Morph.ToString(), Err)
			|| !Wire(Schema, Combined, RV, Set, TEXT("Value"), Err))
		{
			return Err;
		}
		PrevExec = Set;
	}

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(BP);
	FCompilerResultsLog Results;
	FKismetEditorUtilities::CompileBlueprint(BP, EBlueprintCompileOptions::None, &Results);
	if (BP->Status == BS_Error || Results.NumErrors > 0)
	{
		FString Msg = TEXT("AnimBlueprint failed to compile after adding the blink driver");
		for (const TSharedRef<FTokenizedMessage>& M : Results.Messages)
		{
			if (M->GetSeverity() == EMessageSeverity::Error)
			{
				Msg += TEXT("\n") + M->ToText().ToString();
			}
		}
		return Msg;
	}
	return FString();
}

FString UDadmodEditorLibrary::AddHideAttachedMeshes(const FString& AssetPath, const TArray<FName>& Tags)
{
	if (Tags.Num() == 0)
	{
		return FString();
	}
	FString PackagePath, AssetName;
	if (!AssetPath.Split(TEXT("/"), &PackagePath, &AssetName, ESearchCase::CaseSensitive, ESearchDir::FromEnd))
	{
		return TEXT("bad asset path");
	}
	UAnimBlueprint* BP = LoadObject<UAnimBlueprint>(nullptr, *(AssetPath + TEXT(".") + AssetName));
	if (!BP)
	{
		return FString::Printf(TEXT("AnimBlueprint %s not found"), *AssetPath);
	}
	UEdGraph* Graph = FBlueprintEditorUtils::FindEventGraph(BP);
	if (!Graph)
	{
		return TEXT("event graph not found");
	}
	const UEdGraphSchema_K2* Schema = Cast<UEdGraphSchema_K2>(Graph->GetSchema());
	if (!Schema)
	{
		return TEXT("event graph has no K2 schema");
	}
	FString Err;
	const FName UpdateName(TEXT("BlueprintUpdateAnimation"));
	UK2Node_Event* Ev = FBlueprintEditorUtils::FindOverrideForFunction(BP, UAnimInstance::StaticClass(), UpdateName);
	if (!Ev)
	{
		int32 PosY = 0;
		Ev = FKismetEditorUtilities::AddDefaultEventNode(BP, Graph, UpdateName, UAnimInstance::StaticClass(), PosY);
	}
	if (!Ev)
	{
		return TEXT("could not create the Blueprint Update Animation event");
	}
	Ev->SetEnabledState(ENodeEnabledState::Enabled, false);
	Ev->NodeComment.Empty();
	Ev->bCommentBubbleVisible = false;
	Ev->bCommentBubblePinned = false;

	// insert between the event and what it already runs
	UEdGraphPin* EvThen = Ev->FindPin(UEdGraphSchema_K2::PN_Then, EGPD_Output);
	if (!EvThen)
	{
		return TEXT("event has no exec output");
	}
	TArray<UEdGraphPin*> After = EvThen->LinkedTo;
	EvThen->BreakAllPinLinks();

	const FName RV = UEdGraphSchema_K2::PN_ReturnValue;
	const int32 X0 = Ev->NodePosX, Y0 = Ev->NodePosY - 900;
	UK2Node_CallFunction* Actor = AddCall(*Graph, UAnimInstance::StaticClass(), TEXT("GetOwningActor"), X0 + 300, Y0, Err);
	if (!Actor)
	{
		return Err;
	}
	// exec outputs that continue to the next step (exec inputs take several links)
	TArray<TPair<UEdGraphNode*, FName>> Pending = {{Ev, UEdGraphSchema_K2::PN_Then}};
	auto Continue = [&](UEdGraphNode* To) -> bool
	{
		for (const TPair<UEdGraphNode*, FName>& P : Pending)
		{
			if (!Wire(Schema, P.Key, P.Value, To, UEdGraphSchema_K2::PN_Execute, Err))
			{
				return false;
			}
		}
		Pending = {{To, UEdGraphSchema_K2::PN_Then}};
		return true;
	};
	if (Actor->GetExecPin() && !Continue(Actor))
	{
		return Err;
	}
	int32 X = X0 + 600;
	for (const FName& Tag : Tags)
	{
		UK2Node_CallFunction* Find = AddCall(*Graph, AActor::StaticClass(), TEXT("FindComponentByTag"), X, Y0, Err);
		if (!Find || !Wire(Schema, Actor, RV, Find, UEdGraphSchema_K2::PN_Self, Err)
			|| !SetPinDefault(Schema, Find, TEXT("Tag"), Tag.ToString(), Err))
		{
			return Err;
		}
		UEdGraphPin* ClassPin = Find->FindPin(TEXT("ComponentClass"), EGPD_Input);
		if (!ClassPin)
		{
			return TEXT("FindComponentByTag has no ComponentClass pin");
		}
		// DeterminesOutputType: the return pin takes the class given here
		Schema->TrySetDefaultObject(*ClassPin, USkeletalMeshComponent::StaticClass());
		UEdGraphPin* FindRet = Find->FindPin(RV, EGPD_Output);
		if (!FindRet || FindRet->PinType.PinSubCategoryObject.Get() != USkeletalMeshComponent::StaticClass())
		{
			Find->ReconstructNode();
			if (!Wire(Schema, Actor, RV, Find, UEdGraphSchema_K2::PN_Self, Err))
			{
				return Err;
			}
			FindRet = Find->FindPin(RV, EGPD_Output);
			if (!FindRet || FindRet->PinType.PinSubCategoryObject.Get() != USkeletalMeshComponent::StaticClass())
			{
				return TEXT("FindComponentByTag did not take the SkeletalMeshComponent output type");
			}
		}
		X += 300;
		if (Find->GetExecPin() && !Continue(Find))
		{
			return Err;
		}
		// branch on the component first, so GetSkeletalMeshAsset never runs on None (that logs every frame)
		UK2Node_CallFunction* ValidComp = AddCall(*Graph, UKismetSystemLibrary::StaticClass(), TEXT("IsValid"), X, Y0 + 160, Err);
		if (!ValidComp || !Wire(Schema, Find, RV, ValidComp, TEXT("Object"), Err))
		{
			return Err;
		}
		FGraphNodeCreator<UK2Node_IfThenElse> B1C(*Graph);
		UK2Node_IfThenElse* B1 = B1C.CreateNode();
		B1->NodePosX = X + 260;
		B1->NodePosY = Y0;
		B1C.Finalize();
		UK2Node_CallFunction* GetMesh = AddCall(*Graph, USkeletalMeshComponent::StaticClass(), TEXT("GetSkeletalMeshAsset"), X + 260, Y0 + 300, Err);
		UK2Node_CallFunction* ValidMesh = GetMesh ? AddCall(*Graph, UKismetSystemLibrary::StaticClass(), TEXT("IsValid"), X + 520, Y0 + 300, Err) : nullptr;
		if (!ValidMesh
			|| !Wire(Schema, ValidComp, RV, B1, UEdGraphSchema_K2::PN_Condition, Err)
			|| !Continue(B1)
			|| !Wire(Schema, Find, RV, GetMesh, UEdGraphSchema_K2::PN_Self, Err)
			|| !Wire(Schema, GetMesh, RV, ValidMesh, TEXT("Object"), Err))
		{
			return Err;
		}
		FGraphNodeCreator<UK2Node_IfThenElse> B2C(*Graph);
		UK2Node_IfThenElse* B2 = B2C.CreateNode();
		B2->NodePosX = X + 780;
		B2->NodePosY = Y0;
		B2C.Finalize();
		UK2Node_CallFunction* Clear = AddCall(*Graph, USkeletalMeshComponent::StaticClass(), TEXT("SetSkeletalMeshAsset"), X + 1040, Y0, Err);
		if (!Clear
			|| !Wire(Schema, ValidMesh, RV, B2, UEdGraphSchema_K2::PN_Condition, Err)
			|| !Wire(Schema, B1, UEdGraphSchema_K2::PN_Then, B2, UEdGraphSchema_K2::PN_Execute, Err)
			|| !Wire(Schema, B2, UEdGraphSchema_K2::PN_Then, Clear, UEdGraphSchema_K2::PN_Execute, Err)
			|| !Wire(Schema, Find, RV, Clear, UEdGraphSchema_K2::PN_Self, Err))
		{
			return Err;
		}
		Pending = {{B1, UEdGraphSchema_K2::PN_Else}, {B2, UEdGraphSchema_K2::PN_Else}, {Clear, UEdGraphSchema_K2::PN_Then}};
		X += 1400;
	}
	for (UEdGraphPin* In : After)
	{
		for (const TPair<UEdGraphNode*, FName>& P : Pending)
		{
			UEdGraphPin* Out = P.Key->FindPin(P.Value, EGPD_Output);
			if (!Out || !Schema->TryCreateConnection(Out, In))
			{
				return TEXT("could not reconnect the event's previous exec chain");
			}
		}
	}

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(BP);
	FCompilerResultsLog Results;
	FKismetEditorUtilities::CompileBlueprint(BP, EBlueprintCompileOptions::None, &Results);
	if (BP->Status == BS_Error || Results.NumErrors > 0)
	{
		FString Msg = TEXT("AnimBlueprint failed to compile after adding the attached-mesh hiding");
		for (const TSharedRef<FTokenizedMessage>& M : Results.Messages)
		{
			if (M->GetSeverity() == EMessageSeverity::Error)
			{
				Msg += TEXT("\n") + M->ToText().ToString();
			}
		}
		return Msg;
	}
	return FString();
}
